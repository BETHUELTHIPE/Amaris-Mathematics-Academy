"""Record live classes in the academy's Zoom account and keep the videos in private S3.

Shortly before each class the website sets that meeting to record by itself. Zoom makes the
video after the class; a scheduled job copies it to S3 and then moves Zoom's copy to the trash.
"""

from __future__ import annotations

import logging
from collections import defaultdict
from datetime import datetime, timedelta
from typing import Any

from boto3.s3.transfer import TransferConfig
from botocore.exceptions import BotoCoreError, ClientError
from django.conf import settings
from django.core.files.storage import storages
from django.db.models import Q, QuerySet
from django.utils import timezone
from django.utils.dateparse import parse_datetime

from content.models import LiveClassBooking, LiveClassRecording

from .zoom import ZoomClient, ZoomError, meeting_id

logger = logging.getLogger(__name__)

FOLDER = "live-class-recordings"
AGREEMENT_NEEDED = "Agree to the class being recorded before you book."
RECORDING_NOTICE = (
    "This class is recorded. The student, the tutor and the academy can watch the video for a limited time."
)

# A class lasts at least an hour, so an earlier class on the same link has started by now.
SWITCH_ON_BEFORE = timedelta(minutes=20)
# Zoom can take a day or more to finish a video.
LOOK_BACK = timedelta(days=3)
EDGE = timedelta(minutes=30)
OVERRUN = timedelta(minutes=1)
# Longer than the task time limit, so a stopped worker's video is picked up again.
SAVING_LIMIT = timedelta(minutes=35)

# Zoom may make several versions of one class. Keep the one that shows the board and the speaker.
PREFERRED = (
    "shared_screen_with_speaker_view",
    "shared_screen_with_gallery_view",
    "active_speaker",
    "speaker_view",
    "gallery_view",
    "shared_screen",
)

Status = LiveClassBooking.Status


def saved_recordings() -> QuerySet[LiveClassRecording]:
    """Videos that the bucket's expiry rule has not deleted yet."""
    oldest = timezone.now() - timedelta(days=settings.LIVE_CLASS_RECORDING_KEEP_DAYS)
    return LiveClassRecording.objects.filter(saved_at__gt=oldest)


def watchable_recordings() -> QuerySet[LiveClassRecording]:
    """Videos that the class's own student and tutor may watch."""
    return saved_recordings().filter(admin_only=False).order_by("started_at")


def watch_url(recording: LiveClassRecording) -> str:
    return storages["live_class_recordings"].url(recording.s3_key)


def set_recording_for_upcoming_classes() -> int:
    now = timezone.now()
    bookings = list(
        LiveClassBooking.objects.filter(
            status=Status.CONFIRMED,
            recording_set_at__isnull=True,
            slot__starts_at__lte=now + SWITCH_ON_BEFORE,
            slot__ends_at__gt=now,
        ).select_related("slot")
    )
    if not bookings:
        return 0
    try:
        zoom, problem = ZoomClient(), ""
    except ZoomError as exc:
        zoom, problem = None, str(exc)
    done = 0
    for booking in bookings:
        values: dict[str, Any] = {"recording_problem": problem}
        meeting = meeting_id(booking.slot.zoom_join_url)
        if meeting is None:
            values["recording_problem"] = "The tutor's link is not a Zoom meeting link with a meeting number."
        elif zoom is not None:
            try:
                # Also switch it off for a student who never agreed: tutors reuse their links.
                agreed = booking.recording_agreed_at is not None
                host = zoom.set_recording(meeting, agreed)
            except ZoomError as exc:
                values["recording_problem"] = str(exc)
            else:
                values |= {"zoom_host_id": host, "recording_set_at": now}
                done += 1
        LiveClassBooking.objects.filter(pk=booking.pk).update(**values)
    return done


def _moment(value: Any) -> datetime | None:
    moment = parse_datetime(value) if isinstance(value, str) else None
    return moment if moment and timezone.is_aware(moment) else None


def _wanted_files(meeting: dict[str, Any]) -> list[dict[str, Any]]:
    videos = [
        item
        for item in meeting.get("recording_files") or []
        if item.get("file_type") == "MP4" and item.get("id") and item.get("download_url")
    ]
    kinds = {item.get("recording_type") for item in videos}
    best = next((kind for kind in PREFERRED if kind in kinds), None)
    return [item for item in videos if best is None or item.get("recording_type") == best]


def _overlap(booking: LiveClassBooking, start: datetime, end: datetime) -> timedelta:
    return min(end, booking.slot.ends_at) - max(start, booking.slot.starts_at)


def _record_for(item: dict[str, Any], bookings: list[LiveClassBooking]) -> LiveClassRecording | None:
    """Find whose class a video shows. None means it must not be saved."""
    start, end = _moment(item.get("recording_start")), _moment(item.get("recording_end"))
    if not start or not end or end <= start:
        return None
    near = [b for b in bookings if start < b.slot.ends_at + EDGE and end > b.slot.starts_at - EDGE]
    if not near:
        return None
    booking = max(near, key=lambda b: _overlap(b, start, end))
    others = [b for b in near if b.pk != booking.pk and _overlap(b, start, end) > OVERRUN]
    if any(b.recording_agreed_at is None for b in [booking, *others]):
        return None
    recording, _ = LiveClassRecording.objects.get_or_create(
        zoom_file_id=str(item["id"])[:80],
        defaults={"booking": booking, "started_at": start, "ended_at": end, "admin_only": bool(others)},
    )
    return recording


def _zoom_videos(zoom: ZoomClient):
    """Every finished Zoom meeting of recent classes, with its wanted files and their records."""
    now = timezone.now()
    recent = LiveClassBooking.objects.filter(
        status__in=(Status.CONFIRMED, Status.COMPLETED), slot__starts_at__lt=now, slot__ends_at__gt=now - LOOK_BACK
    ).select_related("slot")
    by_meeting = defaultdict(list)
    for booking in recent:
        by_meeting[meeting_id(booking.slot.zoom_join_url)].append(booking)
    # Ask Zoom only while a class that was set to record can still have a video on its way.
    hosts = {b.zoom_host_id for b in recent if b.zoom_host_id and b.recording_agreed_at}
    for host in sorted(hosts):
        first = now - LOOK_BACK - timedelta(days=1)
        try:
            meetings = zoom.recordings(host, first, now + timedelta(days=1))
        except ZoomError as exc:
            logger.warning("Zoom recordings of one tutor could not be listed: %s", exc)
            continue
        for meeting in meetings:
            bookings = by_meeting.get(str(meeting.get("id")), [])
            files = _wanted_files(meeting)
            if bookings and files:
                yield meeting, [(item, _record_for(item, bookings)) for item in files]


def save_new_recordings() -> int:
    """Save one waiting video, and clear from Zoom the meetings that are completely saved."""
    now = timezone.now()
    if not LiveClassBooking.objects.filter(
        recording_agreed_at__isnull=False, recording_set_at__isnull=False, slot__ends_at__gt=now - LOOK_BACK
    ).exists():
        return 0
    zoom = ZoomClient()
    for meeting, files in _zoom_videos(zoom):
        for item, recording in files:
            if recording is None or recording.saved_at or item.get("status", "completed") != "completed":
                continue
            if _claim(recording) and _save(zoom, item, recording):
                return 1
        if all(recording and recording.saved_at for _, recording in files):
            try:
                zoom.trash_recording(str(meeting.get("uuid")))
            except ZoomError as exc:
                logger.warning("A saved recording could not be cleared from Zoom: %s", exc)
    return 0


def _claim(recording: LiveClassRecording) -> bool:
    now = timezone.now()
    free = Q(saving_since__isnull=True) | Q(saving_since__lt=now - SAVING_LIMIT)
    return bool(
        LiveClassRecording.objects.filter(free, pk=recording.pk, saved_at__isnull=True).update(saving_since=now)
    )


class _Counted:
    """Count the bytes that pass from Zoom to S3; a video can be larger than the worker's disk."""

    def __init__(self, source) -> None:
        self.source, self.size = source, 0

    def read(self, amount: int = -1) -> bytes:
        data = self.source.read(amount)
        self.size += len(data)
        return data


def _save(zoom: ZoomClient, item: dict[str, Any], recording: LiveClassRecording) -> bool:
    started = timezone.localtime(recording.started_at)
    key = f"{FOLDER}/{started:%Y/%m}/{recording.booking.reference}/{started:%Y-%m-%d-%H%M}-{recording.pk}.mp4"
    file = storages["live_class_recordings"].bucket.Object(key)  # type: ignore[attr-defined]
    try:
        with zoom.open_download(str(item["download_url"])) as response:
            expected = int(response.headers.get("Content-Length") or item.get("file_size") or 0)
            video = _Counted(response)
            file.upload_fileobj(
                video,
                ExtraArgs={
                    "ContentType": "video/mp4",
                    "ServerSideEncryption": "AES256",
                    # Watched rarely, so stored at about half the usual price.
                    "StorageClass": "STANDARD_IA",
                },
                Config=TransferConfig(multipart_chunksize=16 * 1024 * 1024, use_threads=False),
            )
        if not video.size or video.size != expected or file.content_length != expected:
            file.delete()
            raise ZoomError("The video arrived incomplete.")
    except (ZoomError, OSError, BotoCoreError, ClientError) as exc:
        # Kept for the next run; the admin page shows what went wrong.
        recording.last_error = (str(exc) if isinstance(exc, ZoomError) else type(exc).__name__)[:120]
        recording.saving_since = None
        recording.save(update_fields=("last_error", "saving_since", "updated_at"))
        logger.warning("A class recording was not saved: %s", recording.last_error)
        return False
    recording.s3_key, recording.size_bytes, recording.saved_at = key, video.size, timezone.now()
    recording.last_error, recording.saving_since = "", None
    recording.save()
    return True
