"""Private, explicitly enabled AI mathematics tutoring. No uploads are retained by Amaris."""
from __future__ import annotations

import base64
import io
import json
import logging
import time
import warnings
from urllib.error import URLError
from urllib.request import HTTPRedirectHandler, Request, build_opener

from django.conf import settings
from django.core import signing
from django.core.cache import caches
from django.http import HttpResponse
from drf_spectacular.utils import extend_schema
from PIL import Image, ImageOps, UnidentifiedImageError
from pypdf import PdfReader, PdfWriter
from pypdf.errors import PdfReadError
from rest_framework import serializers
from rest_framework.exceptions import APIException, PermissionDenied, Throttled, ValidationError
from rest_framework.parsers import JSONParser
from rest_framework.response import Response

from .models import LiveClassBooking, VideoRequest
from .student_views import StudentAPIView, _paid_enrollments

MAX_UPLOAD = 12 * 1024 * 1024
MAX_IMAGE = 8 * 1024 * 1024
MAX_PAGES_PER_ANSWER = 6
MAX_STEPS = 8
SALT = "amaris-math-tutor-solution-v1"
logger = logging.getLogger(__name__)


class Unavailable(APIException):
    status_code = 503
    default_detail = "AI Mathematics Tutor is temporarily unavailable. Please try again later."


class ClarificationRequired(APIException):
    status_code = 422
    default_detail = "I could not read the question clearly. Please upload a clearer image or specify the page and question."


class SolveInput(serializers.Serializer):
    asset = serializers.UUIDField(required=False)
    grade = serializers.CharField(max_length=24)
    topic = serializers.CharField(max_length=100)
    question = serializers.CharField(max_length=1400, allow_blank=True, required=False)
    page_from = serializers.IntegerField(min_value=1, max_value=2000, required=False)
    page_to = serializers.IntegerField(min_value=1, max_value=2000, required=False)


class NarrationInput(serializers.Serializer):
    solution_token = serializers.CharField(max_length=18000, trim_whitespace=False)
    step = serializers.IntegerField(min_value=1, max_value=MAX_STEPS)


def paid_access(student):
    # Never use a client-supplied payment ID, email or browser return status.
    return (
        _paid_enrollments(student).exists()
        or LiveClassBooking.objects.filter(
            student=student, status__in=(LiveClassBooking.Status.CONFIRMED, LiveClassBooking.Status.COMPLETED),
            paid_at__isnull=False, gateway_verified_at__isnull=False, amount__gt=0,
        ).exists()
        or VideoRequest.objects.filter(
            student=student, status__in=(VideoRequest.Status.QUEUED, VideoRequest.Status.TUTOR_ASSIGNED,
                VideoRequest.Status.RECORDING, VideoRequest.Status.PROCESSING,
                VideoRequest.Status.REVIEW, VideoRequest.Status.READY),
            paid_at__isnull=False, gateway_verified_at__isnull=False, amount__gt=0,
        ).exists()
    )


def reserve_usage(student, kind):
    # Production activation requires the existing shared Redis-backed cache;
    # never silently fall back to a per-container counter or skip on cache failure.
    hour = int(time.time()) // 3600
    limit, site_limit = {"solve": (4, 60), "narration": (16, 240), "upload": (12, 120)}[kind]
    try:
        quotas = caches["math_tutor_quota"]
        for scope, maximum in ((f"student:{student.pk}", limit), ("site", site_limit)):
            key = f"amaris-math-tutor:{kind}:{hour}:{scope}"
            quotas.add(key, 0, timeout=3700)
            if quotas.incr(key) > maximum:
                raise Throttled(wait=3600 - int(time.time()) % 3600)
    except Throttled:
        raise
    except Exception as exc:
        raise Unavailable() from exc


def _encoded(mime, data):
    return "data:" + mime + ";base64," + base64.b64encode(data).decode("ascii")


def prepare_document(upload, start=None, end=None):
    if not 0 < upload.size <= 60 * 1024 * 1024:
        raise ValidationError("Upload a file of 60 MB or less.")
    header = upload.read(8)
    upload.seek(0)
    if header.startswith(b"%PDF-"):
        if start is not None and end is not None and end < start:
            raise ValidationError("The last page must come after the first page.")
        first = start or 1
        try:
            reader = PdfReader(upload, strict=True)
            if reader.is_encrypted:
                raise ValidationError("Unlock the PDF before uploading it.")
            total = len(reader.pages)
            last = end if end is not None else min(first + MAX_PAGES_PER_ANSWER - 1, total)
            if not 1 <= first <= last <= total or last - first + 1 > MAX_PAGES_PER_ANSWER:
                raise ValidationError("Choose up to six pages within your PDF.")
            writer = PdfWriter()
            for page in range(first - 1, last):
                writer.add_page(reader.pages[page], excluded_keys=["/Annots", "/AA", "/Metadata"])
            buffer = io.BytesIO()
            writer.write(buffer)
            selected = buffer.getvalue()
            if len(selected) > MAX_UPLOAD:
                raise ValidationError("Choose fewer pages or upload a smaller PDF.")
        except (PdfReadError, ValueError, OSError, RecursionError, KeyError, TypeError):
            raise ValidationError("This PDF could not be read. Try an exported copy or clear photos of the questions.") from None
        return {"type": "input_file", "filename": "selected-maths-pages.pdf",
                "file_data": _encoded("application/pdf", selected)}, [first, last, total]
    if start is not None or end is not None:
        raise ValidationError("Page numbers apply only to PDFs.")
    if upload.size > MAX_IMAGE:
        raise ValidationError("Upload an image of 8 MB or less.")
    data = upload.read(MAX_IMAGE + 1)
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(io.BytesIO(data), formats=("JPEG", "PNG", "WEBP")) as image:
                if image.width * image.height > 16_000_000 or getattr(image, "n_frames", 1) != 1:
                    raise ValidationError("…24509 tokens truncated…     except Exception:
            continue
    return queued


@shared_task(ignore_result=True)
def deliver_tutor_application_admin_notices() -> int:
    from content.services.tutor_admin_notifications import deliver_admin_notice

    delivered = 0
    for _ in range(50):
        result = deliver_admin_notice()
        if result is None:
            break
        delivered += int(result)
    return delivered


@shared_task(ignore_result=True)
def deliver_tutor_application_acknowledgements() -> int:
    from content.services.tutor_applications import deliver_application_acknowledgement

    delivered = 0
    for _ in range(50):
        count = deliver_application_acknowledgement()
        delivered += count
        if not count:
            break
    return delivered


@shared_task(ignore_result=True)
def replicate_private_homework() -> int:
    """Periodically process durable pending backups, including legacy promotion."""
    from content.services.homework_storage import pending_homework, replicate_one

    ids = list(pending_homework(timezone.now()).order_by("homework_backup_retry_at", "pk").values_list("pk", flat=True)[:5])
    return sum(replicate_one(pk) for pk in ids)


@shared_task(ignore_result=True)
def deliver_tutor_personnel_forms() -> int:
    from content.tutor_personnel_models import TutorPersonnelRecord
    from content.services.tutor_personnel import deliver_one
    ids = list(TutorPersonnelRecord.objects.filter(submitted_at__isnull=False, emailed_at__isnull=True, retry_at__lte=timezone.now()).order_by("retry_at").values_list("pk", flat=True)[:5])
    return sum(deliver_one(pk) for pk in ids)
