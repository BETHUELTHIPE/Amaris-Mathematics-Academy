"""Direct, owner-bound private S3 multipart uploads for course and requested videos."""
import math
import uuid
from pathlib import PurePath

from botocore.exceptions import ClientError
from django.conf import settings
from django.core import signing
from django.core.exceptions import ValidationError

from .course_media import PREFIX, REQUEST_SCOPE, REQUEST_VIDEO_PREFIX, S3_FORMATS, s3_client

MIB = 2**20
GIB = 2**30
MAX_PARTS = 10_000
MAX_PART_SIZE = 5 * GIB
MAX_OBJECT_SIZE = MAX_PARTS * MAX_PART_SIZE
MULTIPART_THRESHOLD = 128 * MIB
SIGNED_PART_SECONDS = 15 * 60
MAX_SIGN_BATCH = 8
TICKET_SECONDS = 7 * 24 * 60 * 60
MULTIPART_SALT = "academy-private-multipart-video"
SINGLE_SALT = "academy-video-upload"


def multipart_plan(size: int) -> tuple[int, int]:
    if isinstance(size, bool) or not isinstance(size, int) or not 1 <= size <= MAX_OBJECT_SIZE:
        raise ValidationError("Select a video between 1 byte and the S3 object limit (48.8 TiB).")
    part_size = max(32 * MIB, math.ceil(size / (MAX_PARTS * MIB)) * MIB)
    return part_size, math.ceil(size / part_size)


def _asset(asset_id, scope):
    if scope == "admin" and str(asset_id) == "":
        return ""
    try:
        return str(uuid.UUID(str(asset_id)))
    except (ValueError, TypeError, AttributeError):
        raise ValidationError("Invalid video upload target.") from None


def _claims(ticket, *, user_id, asset_id, scope):
    try:
        data = signing.loads(ticket, salt=MULTIPART_SALT, max_age=TICKET_SECONDS)
    except signing.BadSignature:
        raise ValidationError("This upload ticket is invalid or expired.") from None
    if (
        data["actor"] != str(user_id)
        or data["asset"] != _asset(asset_id, scope)
        or data["scope"] != scope
        or not settings.ACADEMY_MEDIA_BUCKET
        or data["bucket"] != settings.ACADEMY_MEDIA_BUCKET
        or data["region"] != settings.ACADEMY_MEDIA_REGION
    ):
        raise ValidationError("This upload does not belong to the selected video.")
    return data


def _target(data, *, upload=False):
    target = {"Bucket": data["bucket"], "Key": data["key"]}
    if upload:
        target["UploadId"] = data["upload"]
    return target


def begin_multipart(*, user_id, asset_id, scope, filename, size, title):
    if scope not in {"admin", "tutor", REQUEST_SCOPE} or not settings.ACADEMY_MEDIA_BUCKET:
        raise ValidationError("Private AWS video uploads are unavailable.")
    asset = _asset(asset_id, scope)
    extension = PurePath(filename).suffix.lower()
    if extension not in S3_FORMATS or (scope == REQUEST_SCOPE and (extension != ".mp4" or size < 16)):
        raise ValidationError("Select a supported private video. Requested videos require MP4.")
    part_size, count = multipart_plan(size)
    session = uuid.uuid4().hex
    folder = f"{REQUEST_VIDEO_PREFIX}{uuid.UUID(asset).hex}/" if scope == REQUEST_SCOPE else f"{PREFIX}videos/"
    data = {
        "actor": str(user_id), "asset": asset, "scope": scope,
        "bucket": settings.ACADEMY_MEDIA_BUCKET, "region": settings.ACADEMY_MEDIA_REGION,
        "key": folder + session + extension, "session": session, "title": title, "size": size, "mime": S3_FORMATS[extension],
        "part_size": part_size, "part_count": count,
    }
    response = s3_client().create_multipart_upload(
        **_target(data),
        ContentType=data["mime"],
        ServerSideEncryption="AES256",
        Metadata={"video-session": session},
    )
    data["upload"] = response["UploadId"]
    return {"ticket": signing.dumps(data, salt=MULTIPART_SALT, compress=True), "part_size": part_size, "part_count": count}


def _part_length(data, number):
    return min(data["part_size"], data["size"] - (number - 1) * data["part_size"])


def sign_multipart_parts(ticket, *, user_id, asset_id, scope, numbers):
    data = _claims(ticket, user_id=user_id, asset_id=asset_id, scope=scope)
    if (
        not isinstance(numbers, (list, tuple))
        or not 1 <= len(numbers) <= MAX_SIGN_BATCH
        or any(isinstance(x, bool) or not isinstance(x, int) or not 1 <= x <= data["part_count"] for x in numbers)
        or len(set(numbers)) != len(numbers)
    ):
        raise ValidationError("Choose up to eight distinct valid upload parts.")
    client = s3_client()
    return [
        {
            "part_number": number,
            "url": client.generate_presigned_url(
                "upload_part",
                Params={**_target(data, upload=True), "PartNumber": number, "ContentLength": _part_length(data, number)},
                ExpiresIn=SIGNED_PART_SECONDS,
            ),
        }
        for number in numbers
    ]


def _provider_manifest(client, data):
    manifest = {}
    pages = client.get_paginator("list_parts").paginate(**_target(data, upload=True))
    for page in pages:
        for part in page.get("Parts", []):
            number, etag = part.get("PartNumber"), part.get("ETag")
            if (
                not isinstance(number, int)
                or not 1 <= number <= data["part_count"]
                or number in manifest
                or part.get("Size") != _part_length(data, number)
                or not isinstance(etag, str)
                or not 1 <= len(etag) <= 128
            ):
                raise ValidationError("S3 has a mismatched video part. Retry or start a new upload.")
            manifest[number] = etag
    if len(manifest) != data["part_count"]:
        raise ValidationError("Some video parts have not reached S3 yet. Finish uploading and retry.")
    return [{"PartNumber": n, "ETag": manifest[n]} for n in sorted(manifest)]


def _assert_completed(client, data):
    try:
        head = client.head_object(**_target(data))
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") in {"404", "NoSuchKey", "NotFound"}:
            raise ValidationError("S3 has not completed this video upload.") from None
        raise
    if (
        head.get("ContentLength") != data["size"]
        or head.get("ContentType") != data["mime"]
        or head.get("ServerSideEncryption") != "AES256"
        or (head.get("Metadata") or {}).get("video-session") != data["session"]
    ):
        raise ValidationError("The completed S3 video does not match this upload.")


def complete_multipart(ticket, *, user_id, asset_id, scope, parts=None):
    data = _claims(ticket, user_id=user_id, asset_id=asset_id, scope=scope)
    client = s3_client()
    try:
        manifest = _provider_manifest(client, data)
        if parts is not None:
            expected = [{"part_number": p["PartNumber"], "etag": p["ETag"]} for p in manifest]
            if parts != expected:
                raise ValidationError("The supplied manifest does not match the uploaded S3 parts.")
        client.complete_multipart_upload(
            **_target(data, upload=True), MultipartUpload={"Parts": manifest}, IfNoneMatch="*",
        )
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") not in {"NoSuchUpload", "PreconditionFailed", "412"}:
            raise
        # A lost completion response may mean S3 assembled this exact object.
    _assert_completed(client, data)
    legacy_claims = {
        "admin": data["actor"], "asset": data["asset"], "provider": "s3", "ref": data["key"],
        "size": data["size"], "title": data["title"], "scope": data["scope"],
    }
    return {
        "key": data["key"], "title": data["title"], "size": data["size"],
        "video_ticket": signing.dumps(legacy_claims, salt=SINGLE_SALT, compress=True),
    }


def cancel_multipart(ticket, *, user_id, asset_id, scope):
    data = _claims(ticket, user_id=user_id, asset_id=asset_id, scope=scope)
    try:
        s3_client().abort_multipart_upload(**_target(data, upload=True))
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") != "NoSuchUpload":
            raise
