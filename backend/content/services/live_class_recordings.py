"""Keep the video of every live class in private S3.

Tutors teach from their own Zoom accounts, which the website cannot reach. They record in Zoom
and upload the video from their dashboard, straight from the browser to S3. A scheduled job
reminds a tutor whose class has ended without a video.
"""

from __future__ import annotations

import uuid
from datetime import timedelta
from pathlib import PurePath

from botocore.exceptions import BotoCoreError, ClientError
from django.conf import settings
from django.core.files.storage import storages
from django.db.models import Q, QuerySet
from django.utils import timezone

from content.models import LiveClassBooking, LiveClassRecording

FOLDER = "live-class-recordings"
FORMATS = {".mp4": "video/mp4", ".m4v": "video/mp4", ".webm": "video/webm"}
MAX_BYTES = 4 * 1024**3
MAX_VIDEOS = 10
UPLOAD_LINK_SECONDS = 30 * 60
# Watched rarely, so stored at about half the usual price.
STORAGE_CLASS = "STANDARD_IA"

AGREEMENT_NEEDED = "Agree to the class being recorded before you book."
RECORDING_NOTICE = (
    "This class is recorded. The student, the tutor and the academy can watch the video for a limited time."
)
TUTOR_INSTRUCTION = (
    "Please record this class: press Record in Zoom when it starts and choose to record on your computer. "
    "Afterwards, upload the video under this booking on your tutor dashboard, then delete your own copy."
)

# How long after the class ends each reminder is sent.
REMINDERS = (timedelta(minutes=15), timedelta(hours=24), timedelta(hours=72))
REMIND_WITHIN = timedelta(days=7)

Status = LiveClassBooking.Status


class RecordingError(Exception):
    """A message that is safe to show to the tutor."""


def saved_recordings() -> QuerySet[LiveClassRecording]:
    """Videos that the bucket's expiry rule has not deleted yet."""
    oldest = timezone.now() - timedelta(days=settings.LIVE_CLASS_RECORDING_KEEP_DAYS)
    return LiveClassRecording.objects.filter(saved_at__gt=oldest)


def watchable_recordings() -> QuerySet[LiveClassRecording]:
    """Videos that the class's own student and tutor may watch."""
    return saved_recordings().filter(hidden_at__isnull=True).order_by("saved_at", "pk")


def watch_url(recording: LiveClassRecording) -> str:
    return storages["live_class_recordings"].url(recording.s3_key)


def _bucket():
    return storages["live_class_recordings"].bucket  # type: ignore[attr-defined]


def _recordable(now) -> QuerySet[LiveClassBooking]:
    """Paid classes that have started and whose student agreed to be recorded."""
    return LiveClassBooking.objects.filter(
        status__in=(Status.CONFIRMED, Status.COMPLETED),
        gateway_verified_at__isnull=False,
        recording_agreed_at__isnull=False,
        slot__starts_at__lte=now,
    )


def can_upload(booking: LiveClassBooking, now) -> bool:
    return bool(
        settings.LIVE_CLASS_RECORDING_ENABLED
        and booking.recording_agreed_at
        and booking.gateway_verified_at
        and booking.status in (Status.CONFIRMED, Status.COMPLETED)
        and booking.slot.starts_at <= now
    )


def begin_upload(*, tutor, reference: str, filename: str, size: int) -> dict:
    """Give the tutor's browser a short-lived address that accepts exactly this one file."""
    if not settings.LIVE_CLASS_RECORDING_ENABLED:
        raise RecordingError("Class recordings are switched off.")
    booking = _recordable(timezone.now()).filter(reference=reference, slot__tutor=tutor).select_related("slot").first()
    if booking is None:
        raise RecordingError("You can upload a recording only for your own paid class, once it has started.")
    suffix = PurePath(filename).suffix.lower()
    if suffix not in FORMATS:
        raise RecordingError("Choose the MP4 video that Zoom saved.")
    if not 0 < size <= MAX_BYTES:
        raise RecordingError("Choose a video of up to 4 GB.")
    if booking.recordings.filter(saved_at__isnull=False).count() >= MAX_VIDEOS:
        raise RecordingError(f"This class already has {MAX_VIDEOS} videos.")

    starts = timezone.localtime(booking.slot.starts_at)
    key = f"{FOLDER}/{starts:%Y/%m}/{booking.reference}/{starts:%Y-%m-%d-%H%M}-{uuid.uuid4().hex}{suffix}"
    headers = {
        "Content-Type": FORMATS[suffix],
        "x-amz-server-side-encryption": "AES256",
        "x-amz-storage-class": STORAGE_CLASS,
        "If-None-Match": "*",
    }
    bucket = _bucket()
    url = bucket.meta.client.generate_presigned_url(
        "put_object",
        Params={
            "Bucket": bucket.name,
            "Key": key,
            "ContentType": FORMATS[suffix],
            "ContentLength": size,
            "ServerSideEncryption": "AES256",
            "StorageClass": STORAGE_CLASS,
            "IfNoneMatch": "*",
        },
        ExpiresIn=UPLOAD_LINK_SECONDS,
    )
    recording = LiveClassRecording.objects.create(booking=booking, s3_key=key, size_bytes=size)
    return {"id": recording.pk, "url": url, "headers": headers}


def _own_recording(tutor, reference: str, recording_id: int) -> LiveClassRecording:
    recording = LiveClassRecording.objects.filter(
        pk=recording_id, booking__reference=reference, booking__slot__tutor=tutor
    ).first()
    if recording is None:
        raise RecordingError("This recording was not found.")
    return recording


def finish_upload(*, tutor, reference: str, recording_id: int) -> LiveClassRecording:
    """Publish the video to the class's student once S3 confirms that all of it arrived."""
    recording = _own_recording(tutor, reference, recording_id)
    if recording.saved_at is None:
        try:
            stored = _bucket().Object(recording.s3_key).content_length
        except (BotoCoreError, ClientError) as exc:
            raise RecordingError("The upload has not finished. Try again in a moment.") from exc
        if stored != recording.size_bytes:
            raise RecordingError("The video did not arrive complete. Upload it again.")
        recording.saved_at = timezone.now()
        recording.save(update_fields=("saved_at", "updated_at"))
    return recording


def hide_recording(*, tutor, reference: str, recording_id: int) -> None:
    """Take a wrong video away from the student at once. Super admins still see it."""
    recording = _own_recording(tutor, reference, recording_id)
    if recording.hidden_at is None:
        recording.hidden_at = timezone.now()
        recording.save(update_fields=("hidden_at", "updated_at"))


def classes_missing_a_video() -> QuerySet[LiveClassBooking]:
    now = timezone.now()
    due = Q()
    for sent, delay in enumerate(REMINDERS):
        due |= Q(recording_reminders=sent, slot__ends_at__lte=now - delay)
    return (
        _recordable(now)
        .filter(due, slot__ends_at__gt=now - REMIND_WITHIN)
        .exclude(pk__in=watchable_recordings().values("booking_id"))
        .order_by("slot__ends_at")
    )
