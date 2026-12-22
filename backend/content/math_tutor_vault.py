"""Private authenticated S3-backed assets. No S3 read URLs leave Django."""

from __future__ import annotations

import hashlib
import re
import uuid
from contextlib import closing, contextmanager
from tempfile import SpooledTemporaryFile

import boto3
from asgiref.sync import sync_to_async
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError
from django.conf import settings
from django.db import transaction
from django.http import Http404, HttpResponse, StreamingHttpResponse
from django.shortcuts import get_object_or_404
from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.exceptions import ValidationError
from rest_framework.parsers import BaseParser, JSONParser
from rest_framework.response import Response

from .math_student_scope import require_matching_scope, require_scope
from .math_tutor_assets import MathTutorAsset as Asset
from .math_tutor_quota import require_generation
from .math_tutor_views import MathTutorBase, Unavailable, reserve_usage

MIB = 1024 * 1024
PART_SIZE = 5 * MIB
SOURCE = {"application/pdf": 60 * MIB, "image/jpeg": 8 * MIB, "image/png": 8 * MIB, "image/webp": 8 * MIB}
VIDEO = {"video/webm": 180 * MIB, "video/mp4": 180 * MIB}
GRADES = (
    [(f"grade-{n}", f"Grade {n}") for n in range(7, 13)]
    + [(f"ncv-level-{n}", f"NC(V) Level {n}") for n in (2, 3, 4)]
    + [("tvet", "TVET"), ("university", "University"), ("other", "Other level")]
)


def assets_bucket():
    bucket = settings.AMARIS_MATH_TUTOR_S3_BUCKET.strip()
    if not bucket:
        raise Unavailable("Private maths storage is not configured.")
    return bucket


def s3():
    return boto3.client(
        "s3",
        region_name=settings.AMARIS_MATH_TUTOR_S3_REGION,
        config=Config(connect_timeout=4, read_timeout=18, retries={"max_attempts": 1}),
    )


@contextmanager
def aws_storage():
    try:
        yield
    except (BotoCoreError, ClientError) as exc:
        raise Unavailable("Private maths storage is temporarily unavailable.") from exc


def scope_assets(rows, student):
    scope = require_scope(student)
    return rows.filter(student=student, curriculum=scope.curriculum, grade=scope.grade_key)


def owner_asset(student, asset_id, **filters):
    return get_object_or_404(scope_assets(Asset.objects.all(), student), id=asset_id, **filters)


def build_key(student, grade, topic, asset_id):
    # Topic labels can contain accidental PII. Keep even user-entered labels out of object keys.
    topic_id = hashlib.sha256(topic.casefold().encode()).hexdigest()[:24]
    return f"students/math-tutor/v1/{student.supabase_user_id}/{grade}/{topic_id}/{asset_id}"


def _valid_type(mime, sample):
    if mime == "application/pdf":
        return sample.startswith(b"%PDF-")
    if mime == "image/jpeg":
        return sample.startswith(b"\xff\xd8\xff")
    if mime == "image/png":
        return sample.startswith(b"\x89PNG\r\n\x1a\n")
    if mime == "image/webp":
        return sample.startswith(b"RIFF") and sample[8:12] == b"WEBP"
    if mime == "video/webm":
        return sample.startswith(b"\x1a\x45\xdf\xa3") and b"webm" in sample[:128]
    if mime == "video/mp4":
        return sample[4:8] == b"ftyp"
    return False


def _data(asset):
    return {
        "id": str(asset.id),
        "kind": asset.kind,
        "grade": asset.grade,
        "topic": asset.topic,
        "mime": asset.mime,
        "created_at": asset.created_at.isoformat(),
        "size": asset.byte_count,
        "source_id": str(asset.source_id) if asset.source_id else None,
    }


class StartInput(serializers.Serializer):
    kind = serializers.ChoiceField(choices=Asset.Kind.values)
    grade = serializers.ChoiceField(choices=GRADES)
    topic = serializers.CharField(max_length=100)
    mime = serializers.ChoiceField(choices=tuple(SOURCE) + tuple(VIDEO))
    size = serializers.IntegerField(min_value=1, max_value=180 * MIB)
    solution_token = serializers.CharField(required=False, max_length=18000)
    generation_id = serializers.UUIDField(required=False)


@extend_schema(exclude=True)
class MathVaultView(MathTutorBase):
    parser_classes = (JSONParser,)

    def get(self, request):
        self.allow_feature()
        assets_bucket()
        raw = request.query_params.get("offset", "0")
        if not re.fullmatch(r"[0-9]{1,9}", raw):
            raise ValidationError("Invalid library page.")
        offset = int(raw)
        size = 40
        from .math_activity_review import MathActivityReview

        rows = list(
            scope_assets(Asset.objects.all(), self.student)
            .filter(status=Asset.Status.READY)
            .exclude(
                generation__stage="ready",
                generation__activity__mark_review__status__in=(
                    MathActivityReview.Status.PENDING,
                    MathActivityReview.Status.VOIDED,
                ),
            )
            .order_by("-created_at", "-pk")[offset : offset + size + 1]
        )
        return Response(
            {"items": [_data(row) for row in rows[:size]], "next_offset": offset + size if len(rows) > size else None}
        )

    @transaction.atomic
    def post(self, request):
        self.allow_feature()
        bucket = assets_bucket()
        form = StartInput(data=request.data)
        form.is_valid(raise_exception=True)
        fields = form.validated_data
        allowed = VIDEO if fields["kind"] == Asset.Kind.LESSON else SOURCE
        if fields["size"] > allowed.get(fields["mime"], 0):
            raise ValidationError("Unsupported file type or size.")
        grade, topic, source, generation = fields["grade"], " ".join(fields["topic"].split()), None, None
        scope = require_scope(self.student)
        if fields["kind"] == Asset.Kind.LESSON:
            # A lesson's grade comes from its signed solution, whose scope is checked when it is read.
            from .math_tutor_views import read_solution_token

            signed = fields.get("solution_token", "")
            token = read_solution_token(self.student, signed)
            generation = require_generation(self.student, fields.get("generation_id"), signed, lock=True)
            if generation.topic_request or (
                generation.activity_id and (generation.stage or settings.AMARIS_MATH_VERIFIED_CORRECTION_ENABLED)
            ):
                raise ValidationError("Verified corrections are rendered on the server and cannot be uploaded.")
            existing = scope_assets(Asset.objects.all(), self.student).filter(generation=generation).first()
            if existing:
                if existing.status == Asset.Status.PENDING and (
                    existing.byte_count != fields["size"] or existing.mime != fields["mime"]
                ):
                    raise ValidationError("Retry the original recording for this lesson.")
                return Response({**_data(existing), "storage_status": existing.status, "part_size": PART_SIZE})
            grade, topic = token["grade"], token["topic"]
            if token.get("source"):
                source = owner_asset(self.student, token["source"], kind=Asset.Kind.SOURCE, status=Asset.Status.READY)
        else:
            require_matching_scope(self.student, scope.curriculum, grade)
        reserve_usage(self.student, "upload")
        asset_id = uuid.uuid4()
        key = build_key(self.student, grade, topic, asset_id)
        with aws_storage():
            client = s3()
            upload_id = client.create_multipart_upload(
                Bucket=bucket,
                Key=key,
                ContentType=fields["mime"],
                ServerSideEncryption="AES256",
                CacheControl="private, no-store",
            )["UploadId"]
            try:
                asset = Asset.objects.create(
                    id=asset_id,
                    student=self.student,
                    source=source,
                    generation=generation,
                    kind=fields["kind"],
                    grade=grade,
                    topic=topic,
                    curriculum=scope.curriculum,
                    mime=fields["mime"],
                    byte_count=fields["size"],
                    key=key,
                    upload_id=upload_id,
                )
            except Exception:
                client.abort_multipart_upload(Bucket=bucket, Key=key, UploadId=upload_id)
                raise
        return Response({**_data(asset), "storage_status": asset.status, "part_size": PART_SIZE}, status=201)


class ChunkParser(BaseParser):
    media_type = "application/octet-stream"

    def parse(self, stream, media_type=None, parser_context=None):
        data = stream.read(PART_SIZE + 1)
        if len(data) > PART_SIZE:
            raise ValidationError("This upload part is too large.")
        return {"bytes": data}


@extend_schema(exclude=True)
class MathVaultPartView(MathTutorBase):
    parser_classes = (ChunkParser,)

    @transaction.atomic
    def put(self, request, asset_id, part):
        self.allow_feature()
        bucket = assets_bucket()
        asset = get_object_or_404(
            scope_assets(Asset.objects.select_for_update(), self.student), id=asset_id, status=Asset.Status.PENDING
        )
        expected = min(PART_SIZE, asset.byte_count - (part - 1) * PART_SIZE)
        if part < 1 or expected <= 0:
            raise ValidationError("Invalid upload part.")
        data = request.data["bytes"]
        if len(data) != expected or (part == 1 and not _valid_type(asset.mime, data[:128])):
            raise ValidationError("The upload part or file format did not match the selected file.")
        with aws_storage():
            s3().upload_part(
                Bucket=bucket,
                Key=asset.key,
                UploadId=asset.upload_id,
                PartNumber=part,
                Body=data,
                ContentLength=len(data),
            )
        return Response(status=204)


def _verify_uploaded_video(client, bucket, asset):
    """Verify actual media bytes, not client-reported duration."""
    from pathlib import Path
    from tempfile import TemporaryDirectory

    from .math_correction_quality import _duration, _probe

    try:
        response = client.get_object(Bucket=bucket, Key=asset.key)
        if response["ContentLength"] != asset.byte_count:
            response["Body"].close()
            raise ValueError("video size mismatch")
        with TemporaryDirectory(prefix="amaris-video-duration-") as tmp:
            movie = Path(tmp) / "lesson"
            count = 0
            with closing(response["Body"]) as body, movie.open("wb") as out:
                for chunk in body.iter_chunks(256 * 1024):
                    count += len(chunk)
                    if count > asset.byte_count:
                        raise ValueError("video size mismatch")
                    out.write(chunk)
            if count != asset.byte_count:
                raise ValueError("video size mismatch")
            media = _probe(movie)
            types = [stream["codec_type"] for stream in media["streams"]]
            if _duration(media) > 900 or sorted(types) != ["audio", "video"]:
                raise ValueError("invalid video duration or streams")
    except Exception:
        raise ValidationError(
            "The recording could not be verified as a valid video of at most 15 minutes. Record a shorter lesson."
        ) from None


@extend_schema(exclude=True)
class MathVaultFinishView(MathTutorBase):
    @transaction.atomic
    def post(self, request, asset_id):
        self.allow_feature()
        bucket = assets_bucket()
        asset = get_object_or_404(scope_assets(Asset.objects.select_for_update(), self.student), id=asset_id)
        if asset.status == Asset.Status.READY:
            return Response(_data(asset))
        if asset.generation_id and (
            asset.generation.topic_request
            or (
                asset.generation.activity_id
                and (asset.generation.stage or settings.AMARIS_MATH_VERIFIED_CORRECTION_ENABLED)
            )
        ):
            raise ValidationError("Verified corrections are rendered on the server and cannot be uploaded.")
        with aws_storage():
            client = s3()
            try:
                listing = client.list_parts(Bucket=bucket, Key=asset.key, UploadId=asset.upload_id)
            except ClientError as exc:
                # Retry after Complete succeeded but the original response/DB commit was lost.
                if exc.response.get("Error", {}).get("Code") != "NoSuchUpload":
                    raise
                listing = None
            if listing is not None:
                parts = sorted(listing.get("Parts", []), key=lambda part: part["PartNumber"])
                count = (asset.byte_count + PART_SIZE - 1) // PART_SIZE
                if (
                    listing.get("IsTruncated")
                    or len(parts) != count
                    or any(
                        part["PartNumber"] != index
                        or part["Size"] != min(PART_SIZE, asset.byte_count - (index - 1) * PART_SIZE)
                        for index, part in enumerate(parts, 1)
                    )
                ):
                    raise ValidationError("Upload all parts before saving this file.")
                client.complete_multipart_upload(
                    Bucket=bucket,
                    Key=asset.key,
                    UploadId=asset.upload_id,
                    MultipartUpload={"Parts": [{"ETag": p["ETag"], "PartNumber": p["PartNumber"]} for p in parts]},
                )
            stored = client.head_object(Bucket=bucket, Key=asset.key)
            if stored["ContentLength"] != asset.byte_count or stored["ContentType"] != asset.mime:
                raise ValidationError("The saved object does not match this upload.")
            if asset.kind == Asset.Kind.LESSON:
                _verify_uploaded_video(client, bucket, asset)
        asset.status, asset.upload_id = Asset.Status.READY, ""
        asset.save(update_fields=("status", "upload_id"))
        return Response(_data(asset))


@contextmanager
def private_source(student, asset_id, *, staff_review=False):
    # Staff review independently validates actor privilege and audited activity ownership.
    rows = Asset.objects.filter(student=student) if staff_review else scope_assets(Asset.objects.all(), student)
    asset = get_object_or_404(rows, id=asset_id, kind=Asset.Kind.SOURCE, status=Asset.Status.READY)
    with aws_storage():
        data = s3().get_object(Bucket=assets_bucket(), Key=asset.key)
        if data["ContentLength"] != asset.byte_count:
            data["Body"].close()
            raise Unavailable("The saved document could not be verified.")
        with closing(data["Body"]) as body, SpooledTemporaryFile(max_size=MIB) as temp:
            total = 0
            for chunk in body.iter_chunks(256 * 1024):
                total += len(chunk)
                if total > asset.byte_count:
                    raise Unavailable()
                temp.write(chunk)
            if total != asset.byte_count:
                raise Unavailable()
            temp.seek(0)
            # Readers check the upload's size the way they would for a Django file.
            temp.size = total  # type: ignore[attr-defined]
            yield asset, temp


def parse_range(header, size):
    if not header:
        return None
    match = re.fullmatch(r"bytes=(\d{0,15})-(\d{0,15})", header)
    if not match or not any(match.groups()):
        raise ValueError
    start, end = match.groups()
    if not start:
        n = int(end)
        if n == 0:
            raise ValueError
        return max(0, size - n), size - 1
    low = int(start)
    high = min(size - 1, int(end)) if end else size - 1
    if low > high:
        raise ValueError
    return low, high


@extend_schema(exclude=True)
class MathVaultPlaybackView(MathTutorBase):
    def get(self, request, asset_id):
        self.allow_feature()
        asset = owner_asset(self.student, asset_id, status=Asset.Status.READY)
        document = asset.kind == Asset.Kind.SOURCE
        if not document and asset.generation_id and asset.generation.topic_request:
            if (
                not settings.AMARIS_MATH_TOPIC_LESSONS_ENABLED
                or asset.generation.stage != "ready"
                or not asset.generation.verified_at
                or asset.generation.student_id != self.student.pk
            ):
                raise Http404
        elif not document and asset.generation_id and asset.generation.stage == "ready":
            from .math_activity_models import MathTutorActivity
            from .math_activity_review import MathActivityReview

            approved = (
                MathTutorActivity.objects.filter(
                    pk=asset.generation.activity_id,
                    student=self.student,
                    photo_id=asset.source_id,
                    submitted_photo_id=asset.source_id,
                    status=MathTutorActivity.Status.FINAL,
                )
                .exclude(mark_review__status__in=(MathActivityReview.Status.PENDING, MathActivityReview.Status.VOIDED))
                .exists()
            )
            if not approved:
                raise Http404
        try:
            requested = parse_range(request.headers.get("Range"), asset.byte_count)
        except ValueError:
            return HttpResponse(status=416, headers={"Content-Range": f"bytes */{asset.byte_count}"})
        options = {}
        if requested:
            options["Range"] = f"bytes={requested[0]}-{requested[1]}"
        with aws_storage():
            try:
                data = s3().get_object(Bucket=assets_bucket(), Key=asset.key, **options)
            except ClientError as exc:
                if exc.response.get("Error", {}).get("Code") in ("NoSuchKey", "404"):
                    raise Http404 from exc
                raise
        body = data["Body"]

        async def chunks():
            read = sync_to_async(body.read, thread_sensitive=False)
            try:
                while chunk := await read(256 * 1024):
                    yield chunk
            finally:
                await sync_to_async(body.close, thread_sensitive=False)()

        length = requested[1] - requested[0] + 1 if requested else asset.byte_count
        headers = {
            "Content-Length": str(length),
            "Accept-Ranges": "bytes",
            "X-Content-Type-Options": "nosniff",
            "Content-Disposition": "attachment" if document else "inline",
            "Cross-Origin-Resource-Policy": "same-origin",
            "Referrer-Policy": "no-referrer",
        }
        if requested:
            headers["Content-Range"] = f"bytes {requested[0]}-{requested[1]}/{asset.byte_count}"
        return StreamingHttpResponse(
            chunks(),
            status=206 if requested else 200,
            content_type="application/octet-stream" if document else asset.mime,
            headers=headers,
        )
