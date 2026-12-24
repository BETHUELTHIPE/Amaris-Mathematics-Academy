"""Files of up to 1 GB go from the browser to private AWS S3 in small parts.

The website servers never hold a whole file: they sign each part, check the finished
object, and hand the form a DirectUploadedFile that the usual validators can read.
Objects carry an "unclaimed" tag until a saved form uses them, and an S3 lifecycle rule
removes whatever keeps that tag (see deploy/aws/course-media/staging.yml).
"""

from __future__ import annotations

import hashlib
import io
import uuid
from contextlib import closing
from datetime import timedelta
from pathlib import Path
from typing import Any

from botocore.exceptions import BotoCoreError, ClientError
from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.files.storage import storages
from django.core.files.uploadedfile import UploadedFile
from django.db.models import Count, Sum
from django.utils import timezone
from django.utils.http import content_disposition_header
from PIL import Image, UnidentifiedImageError

from content.direct_upload_models import DirectUpload

from .course_media import s3_client

GIB = 1024**3
MIB = 1024**2
MAX_BYTES = GIB
PART_BYTES = 8 * MIB
PART_URLS = 16
PREFIX = "academy-media/uploads/v1/"
UNCLAIMED_TAG = "amaris-upload=unclaimed"
STORAGE_ERRORS = (BotoCoreError, ClientError)

DOCUMENTS = {".pdf": "application/pdf", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png"}
OFFICE = {
    ".pdf": "application/pdf",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    ".pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    ".txt": "text/plain",
}
MARKETING = {**DOCUMENTS, ".webp": "image/webp", ".webm": "video/webm", ".mp4": "video/mp4"}
# Course resources accept any type, as they always have; an unknown one is only ever a download.
PURPOSES: dict[str, dict[str, str] | None] = {
    "video-request": DOCUMENTS,
    "tutor-application": DOCUMENTS,
    "homework": OFFICE,
    "library": OFFICE,
    "admin-library": OFFICE,
    "admin-announcement": MARKETING,
    "admin-resource": None,
}


class DirectUploadUnavailable(OSError):
    """Storage could not answer. An OSError, so forms report it as they do any storage failure."""


class RemoteFile(io.RawIOBase):
    """Read an S3 object in ranges, so checking a 1 GB file never downloads all of it."""

    def __init__(self, key, size):
        super().__init__()
        self.key, self.size, self.position, self.client = key, size, 0, s3_client()

    def readable(self):
        return True

    def seekable(self):
        return True

    def tell(self):
        return self.position

    def seek(self, offset, whence=io.SEEK_SET):
        position = {io.SEEK_SET: 0, io.SEEK_CUR: self.position, io.SEEK_END: self.size}[whence] + offset
        if position < 0:
            raise ValueError("negative seek position")
        self.position = position
        return position

    def readinto(self, buffer):
        length = min(len(buffer), self.size - self.position)
        if length <= 0:
            return 0
        try:
            response = self.client.get_object(
                Bucket=settings.ACADEMY_MEDIA_BUCKET,
                Key=self.key,
                Range=f"bytes={self.position}-{self.position + length - 1}",
            )
            with closing(response["Body"]) as body:
                data = body.read()
        except STORAGE_ERRORS as exc:
            raise DirectUploadUnavailable("Private upload storage did not answer.") from exc
        buffer[: len(data)] = data
        self.position += len(data)
        return len(data)


class DirectUploadedFile(UploadedFile):
    """A finished direct upload that behaves like a file posted with the form."""

    def __init__(self, row: DirectUpload):
        self.row = row
        super().__init__(
            file=io.BufferedReader(RemoteFile(row.key, row.size_bytes), 4 * MIB),
            name=row.original_name,
            content_type=row.content_type,
            size=row.size_bytes,
        )

    def claim(self) -> str:
        """Keep the object for good and return its key. Works once."""
        if not DirectUpload.objects.filter(pk=self.row.pk, status=DirectUpload.Status.READY).update(
            status=DirectUpload.Status.CLAIMED
        ):
            raise ValidationError("This file was already used. Choose it again.")
        try:
            # Before the form commits: a saved form must never point at an object that S3 will expire.
            s3_client().delete_object_tagging(Bucket=settings.ACADEMY_MEDIA_BUCKET, Key=self.row.key)
        except STORAGE_ERRORS as exc:
            raise DirectUploadUnavailable("Private upload storage did not answer.") from exc
        return self.row.key


def enabled():
    return bool(settings.AMARIS_DIRECT_UPLOADS_ENABLED and settings.ACADEMY_MEDIA_BUCKET)


def is_direct(name):
    return bool(name) and name.startswith(PREFIX)


def direct_file(value) -> DirectUploadedFile | None:
    """The direct upload behind a form value or an unsaved model file, if there is one."""
    inner = value if isinstance(value, DirectUploadedFile) else getattr(value, "_file", None)
    return inner if isinstance(inner, DirectUploadedFile) else None


def _check_allowance(owner, size):
    rows = DirectUpload.objects.filter(created_at__gte=timezone.now() - timedelta(days=1))
    mine = rows.filter(owner=owner).aggregate(size=Sum("size_bytes"), count=Count("pk"))
    if (mine["size"] or 0) + size > settings.AMARIS_DIRECT_UPLOAD_ACCOUNT_DAILY_GB * GIB or mine[
        "count"
    ] >= settings.AMARIS_DIRECT_UPLOAD_ACCOUNT_DAILY_FILES:
        raise ValidationError("You have reached today's upload allowance. Try again tomorrow.")
    everyone = rows.aggregate(size=Sum("size_bytes"))["size"] or 0
    if everyone + size > settings.AMARIS_DIRECT_UPLOAD_SITE_DAILY_GB * GIB:
        raise ValidationError("The website has reached today's upload allowance. Try again tomorrow.")


def begin(*, owner: str, purpose: str, filename: str, size: int) -> DirectUpload:
    name = Path(filename.replace("\\", "/")).name[:255]
    suffix = Path(name).suffix.lower()
    allowed = PURPOSES[purpose]
    if allowed is not None and suffix not in allowed:
        raise ValidationError("This file type is not accepted here.")
    if not 0 < size <= MAX_BYTES:
        raise ValidationError("Choose a non-empty file of up to 1 GB.")
    if len(suffix) > 12 or not suffix.lstrip(".").isalnum():
        suffix = ""
    _check_allowance(owner, size)
    content_type = (allowed or {**OFFICE, **MARKETING}).get(suffix, "application/octet-stream")
    key = f"{PREFIX}{purpose}/{uuid.uuid4().hex}{suffix}"
    try:
        upload_id = s3_client().create_multipart_upload(
            Bucket=settings.ACADEMY_MEDIA_BUCKET,
            Key=key,
            ContentType=content_type,
            ServerSideEncryption="AES256",
            CacheControl="private, no-store",
            Tagging=UNCLAIMED_TAG,
        )["UploadId"]
    except STORAGE_ERRORS as exc:
        raise DirectUploadUnavailable("Private upload storage did not answer.") from exc
    return DirectUpload.objects.create(
        owner=owner,
        purpose=purpose,
        original_name=name,
        content_type=content_type,
        size_bytes=size,
        key=key,
        upload_id=upload_id,
    )


def part_count(row):
    return (row.size_bytes + PART_BYTES - 1) // PART_BYTES


def part_size(row, number):
    return min(PART_BYTES, row.size_bytes - (number - 1) * PART_BYTES)


def part_urls(row: DirectUpload, first: int) -> dict[int, str]:
    if row.status != DirectUpload.Status.PENDING or not 1 <= first <= part_count(row):
        raise ValidationError("This upload has ended. Choose the file again.")
    client = s3_client()
    try:
        return {
            number: client.generate_presigned_url(
                "upload_part",
                Params={
                    "Bucket": settings.ACADEMY_MEDIA_BUCKET,
                    "Key": row.key,
                    "UploadId": row.upload_id,
                    "PartNumber": number,
                    # Signed, so a part cannot be larger than the size that was allowed.
                    "ContentLength": part_size(row, number),
                },
                ExpiresIn=3600,
            )
            for number in range(first, min(first + PART_URLS, part_count(row) + 1))
        }
    except STORAGE_ERRORS as exc:
        raise DirectUploadUnavailable("Private upload storage did not answer.") from exc


def _join_parts(client, row):
    target = {"Bucket": settings.ACADEMY_MEDIA_BUCKET, "Key": row.key}
    try:
        listing = client.list_parts(**target, UploadId=row.upload_id)
    except ClientError as exc:
        # The parts were joined by an earlier attempt whose answer was lost.
        if exc.response.get("Error", {}).get("Code") != "NoSuchUpload":
            raise
    else:
        parts = sorted(listing.get("Parts", []), key=lambda part: part["PartNumber"])
        if [(part["PartNumber"], part["Size"]) for part in parts] != [
            (number, part_size(row, number)) for number in range(1, part_count(row) + 1)
        ]:
            raise ValidationError("Part of the file did not arrive. Try the upload again.")
        client.complete_multipart_upload(
            **target,
            UploadId=row.upload_id,
            MultipartUpload={"Parts": [{"ETag": part["ETag"], "PartNumber": part["PartNumber"]} for part in parts]},
        )


def _sha256(client, row):
    digest, count = hashlib.sha256(), 0
    response = client.get_object(Bucket=settings.ACADEMY_MEDIA_BUCKET, Key=row.key)
    with closing(response["Body"]) as body:
        for chunk in body.iter_chunks(MIB):
            digest.update(chunk)
            count += len(chunk)
    if count != row.size_bytes:
        raise ValidationError("The stored file does not match the file you chose. Try the upload again.")
    return digest.hexdigest()


def check_document(upload, content_type):
    """PDF, JPEG or PNG content must match the type it was sent as."""
    upload.seek(0)
    if content_type == "application/pdf":
        if not upload.read(5) == b"%PDF-":
            raise ValidationError("The uploaded PDF is not valid.")
        return
    try:
        with Image.open(upload) as image:
            actual = (image.format or "").upper()
            if upload.size <= 32 * MIB:
                image.verify()
    except (UnidentifiedImageError, Image.DecompressionBombError, SyntaxError, ValueError, OSError) as exc:
        if isinstance(exc, DirectUploadUnavailable):
            raise
        raise ValidationError("The uploaded image is not valid.") from exc
    if actual != ("JPEG" if content_type == "image/jpeg" else "PNG"):
        raise ValidationError("The uploaded image type does not match its content.")


def finish(row: DirectUpload) -> DirectUpload:
    """Join the parts and check the content. Safe to repeat after a lost answer."""
    from content.library_models import validate_library_file

    if row.status != DirectUpload.Status.PENDING:
        return row
    client = s3_client()
    try:
        _join_parts(client, row)
        # Reading 1 GB takes a while, so no database transaction is open here.
        digest = _sha256(client, row)
    except STORAGE_ERRORS as exc:
        raise DirectUploadUnavailable("Private upload storage did not answer.") from exc
    allowed = PURPOSES[row.purpose]
    if allowed is DOCUMENTS:
        check_document(DirectUploadedFile(row), row.content_type)
    elif allowed is OFFICE:
        validate_library_file(DirectUploadedFile(row))
    DirectUpload.objects.filter(pk=row.pk, status=DirectUpload.Status.PENDING).update(
        status=DirectUpload.Status.READY, sha256=digest
    )
    row.refresh_from_db()
    return row


def ready_file(upload_id: object, *, purpose: str, owner: str | None = None) -> DirectUploadedFile:
    """Admin forms pass no owner: their pages are staff-only and an id cannot be guessed."""
    try:
        rows = DirectUpload.objects.filter(
            pk=uuid.UUID(str(upload_id)), purpose=purpose, status=DirectUpload.Status.READY
        )
    except ValueError:
        rows = DirectUpload.objects.none()
    row = (rows.filter(owner=owner) if owner else rows).first()
    if row is None:
        raise ValidationError("The uploaded file is no longer available. Choose it again.")
    return DirectUploadedFile(row)


def form_data(request, fields, *, purpose: str, owner: str) -> Any:
    """The posted form, with each "<field>_upload" id replaced by the file it names."""
    from django.http import QueryDict

    data: Any = QueryDict(mutable=True)
    for name in request.data:
        data.setlist(name, request.data.getlist(name))
    for field in fields:
        ids = [value for value in data.pop(f"{field}_upload", []) if value]
        if ids:
            if len(ids) > 10 or len(set(ids)) != len(ids):
                raise ValidationError("Choose each file once.")
            files = [ready_file(value, purpose=purpose, owner=owner) for value in ids]
            data.setlist(field, [*data.getlist(field), *files])
    return data


def download_url(key, filename):
    """A short-lived private link that always downloads, never opens, the file."""
    try:
        backend: Any = storages["academy_media"]
        return backend.url(
            key,
            parameters={
                "ResponseContentDisposition": content_disposition_header(True, filename),
                "ResponseContentType": "application/octet-stream",
                "ResponseCacheControl": "private, no-store",
            },
            expire=300,
        )
    except STORAGE_ERRORS as exc:
        raise DirectUploadUnavailable("Private upload storage did not answer.") from exc
