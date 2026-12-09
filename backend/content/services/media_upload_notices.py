"""Optional, private emails for completed uploads, never for a draft upload ticket."""
from datetime import timedelta
from pathlib import PurePosixPath

from celery import shared_task
from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from django.db import transaction
from django.utils import timezone

from content.media_notification_models import MediaUploadNotice as Notice
from content.models import VideoAsset, VideoRequest
from content.services.official_letterhead import official_letterhead_email

TUTOR_GROUP = "Tutors"
REVIEW_PERMISSIONS = {
    Notice.Kind.LESSON: "content.change_videoasset",
    Notice.Kind.REQUESTED: "content.change_videorequest",
}


def _address(value):
    address = (value or "").strip().lower()
    try:
        validate_email(address)
    except ValidationError:
        return ""
    return address


def _reviewer_address(kind, *, excluding):
    address = _address(settings.MEDIA_REVIEW_NOTIFICATION_EMAIL)
    if not address or address == excluding:
        return ""
    users = list(get_user_model().objects.filter(email__iexact=address, is_active=True, is_staff=True)[:2])
    if len(users) == 1 and users[0].has_perm(REVIEW_PERMISSIONS[kind]):
        return address
    return ""


def queue_media_upload_notices(*, kind, record_id, upload_id, uploader):
    """Call only from successful authenticated finalize inside its DB transaction."""
    if not settings.MEDIA_UPLOAD_NOTICES_ENABLED:
        return
    tutor = _address(uploader.email)
    if not tutor or not uploader.is_active or not uploader.groups.filter(name=TUTOR_GROUP).exists():
        return
    for audience, recipient in (
        (Notice.Audience.TUTOR, tutor),
        (Notice.Audience.REVIEWER, _reviewer_address(kind, excluding=tutor)),
    ):
        if recipient:
            Notice.objects.get_or_create(
                kind=kind,
                upload_id=upload_id,
                audience=audience,
                defaults={"record_id": record_id, "uploader": uploader, "recipient": recipient},
            )


def _still_eligible(notice):
    tutor = notice.uploader
    if tutor is None or not tutor.is_active or not tutor.groups.filter(name=TUTOR_GROUP).exists():
        return False
    current_tutor = _address(tutor.email)
    if notice.audience == Notice.Audience.REVIEWER:
        if notice.recipient != _reviewer_address(notice.kind, excluding=current_tutor):
            return False
    elif notice.recipient != current_tutor:
        return False
    reviewer = notice.audience == Notice.Audience.REVIEWER
    if notice.kind == Notice.Kind.LESSON:
        records = VideoAsset.objects.filter(pk=notice.record_id, submitted_by=tutor)
        return (records.filter(is_published=False) if reviewer else records).exists()
    item = VideoRequest.objects.filter(pk=notice.record_id, assigned_tutor=tutor).first()
    return bool(
        item
        and item.video_provider == VideoRequest.VideoProvider.S3
        and PurePosixPath(item.video_external_id).stem == notice.upload_id.hex
        and (not reviewer or item.status == VideoRequest.Status.REVIEW)
    )


def _deliver_one():
    with transaction.atomic():
        notice = (
            Notice.objects.select_for_update(skip_locked=True)
            .filter(state=Notice.State.PENDING, next_attempt_at__lte=timezone.now())
            .order_by("next_attempt_at", "id")
            .first()
        )
        if notice is None:
            return None
        if not _still_eligible(notice):
            notice.state = Notice.State.CANCELLED
            notice.save(update_fields=("state",))
            return False
        subject = "Amaris tutor video upload received"
        heading = "Your video upload was received"
        body = "Sign in to your Tutor Dashboard to check the submission. The upload does not make it public."
        if notice.audience == Notice.Audience.REVIEWER:
            subject = "Amaris video upload ready for staff review"
            heading = "A tutor video is awaiting review"
            section = "Video assets" if notice.kind == Notice.Kind.LESSON else "Video requests"
            body = f"Sign in to authorized Django Admin and open {section} to review the submission."
        try:
            message = official_letterhead_email(
                subject=subject,
                heading=heading,
                body_lines=[f"Submission type: {notice.get_kind_display()}", body],
                reference=str(notice.record_id),
                to=[notice.recipient],
            )
            if message.send(fail_silently=False) != 1:
                raise OSError("Media upload mail was not accepted.")
        except OSError:
            notice.attempts += 1
            notice.next_attempt_at = timezone.now() + timedelta(seconds=min(3600, 60 * 2 ** min(notice.attempts, 6)))
            notice.save(update_fields=("attempts", "next_attempt_at"))
            return False
        notice.state = Notice.State.SENT
        notice.sent_at = timezone.now()
        notice.save(update_fields=("state", "sent_at"))
        return True


@shared_task(name="content.deliver_media_upload_notices", ignore_result=True)
def deliver_media_upload_notices():
    if not settings.MEDIA_UPLOAD_NOTICES_ENABLED:
        return 0
    delivered = 0
    for _ in range(50):
        result = _deliver_one()
        if result is None:
            break
        delivered += int(result)
    return delivered
