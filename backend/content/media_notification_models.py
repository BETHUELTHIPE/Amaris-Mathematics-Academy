"""Durable, opt-in media upload acknowledgements."""
from django.conf import settings
from django.db import models
from django.utils import timezone


class MediaUploadNotice(models.Model):
    class Kind(models.TextChoices):
        LESSON = "lesson", "Course lesson video"
        REQUESTED = "request", "Requested lesson video"

    class Audience(models.TextChoices):
        TUTOR = "tutor", "Uploader"
        REVIEWER = "reviewer", "Media reviewer"

    class State(models.TextChoices):
        PENDING = "pending", "Pending"
        SENT = "sent", "Accepted by email backend"
        CANCELLED = "cancelled", "No longer eligible"

    kind = models.CharField(max_length=8, choices=Kind.choices)
    audience = models.CharField(max_length=8, choices=Audience.choices)
    record_id = models.UUIDField()
    upload_id = models.UUIDField()
    uploader = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL)
    recipient = models.EmailField()
    state = models.CharField(max_length=10, choices=State.choices, default=State.PENDING)
    attempts = models.PositiveSmallIntegerField(default=0)
    next_attempt_at = models.DateTimeField(default=timezone.now)
    sent_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=("kind", "upload_id", "audience"), name="unique_media_upload_audience"),
        ]
        indexes = [
            models.Index(fields=("state", "next_attempt_at"), name="media_upload_notice_pending"),
        ]
