"""One manifest per completed week, with a private notification outbox."""

import uuid

from django.conf import settings
from django.core.validators import RegexValidator
from django.db import models


class ReportRun(models.Model):
    class Status(models.TextChoices):
        RUNNING = "RUNNING", "Running"
        SUCCEEDED = "SUCCEEDED", "Succeeded"
        FAILED = "FAILED", "Failed"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    report_type = models.CharField(max_length=16, default="WEEKLY")
    period_start = models.DateTimeField()
    period_end = models.DateTimeField()
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.RUNNING)
    attempts = models.PositiveSmallIntegerField(default=0)
    next_retry_at = models.DateTimeField(null=True, blank=True)
    counts = models.JSONField(default=dict)
    artifacts = models.JSONField(default=dict)
    figures = models.JSONField(default=dict)
    failure_code = models.CharField(max_length=64, blank=True)
    started_at = models.DateTimeField(auto_now_add=True)
    finished_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ("-period_start",)
        constraints = [
            models.UniqueConstraint(fields=("report_type", "period_start"), name="school_report_once_per_period"),
            models.CheckConstraint(
                condition=models.Q(period_end__gt=models.F("period_start")), name="school_report_ordered_period"
            ),
        ]


class ReportNotificationLog(models.Model):
    """Separate from upload-only NotificationLog; never stores report or learner contents."""

    class Status(models.TextChoices):
        PENDING = "PENDING", "Queued"
        SENDING = "SENDING", "Submission uncertain; do not replay"
        SENT = "SENT", "Accepted by mail server"
        FAILED = "FAILED", "Known not sent"
        CANCELLED = "CANCELLED", "Recipient no longer eligible"

    run = models.ForeignKey(ReportRun, on_delete=models.PROTECT, related_name="notifications")
    audience = models.CharField(max_length=10)
    address = models.EmailField()
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.PENDING)
    created_at = models.DateTimeField(auto_now_add=True)
    accepted_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=("run", "audience", "address"), name="school_report_mail_once"),
        ]
        indexes = [models.Index(fields=("status", "created_at"), name="school_report_mail_pending")]


class TutorReportContact(models.Model):
    """Cell number explicitly linked to the tutor account by verified staff."""

    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE,
                                related_name="tutor_report_contact",
                                limit_choices_to={"groups__name": "Tutors", "is_active": True})
    cell = models.CharField(max_length=12, blank=True, validators=[
        RegexValidator(r"^(?:0|\+27)[1-9][0-9]{8}$", "Enter an SA cell number in 0XX or +27 format.")
    ])
