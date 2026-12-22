"""Durable, private outbox for verified classroom correction-video notices."""

from uuid import uuid4

from django.db import models


class MathCorrectionReadyNotice(models.Model):
    class Audience(models.TextChoices):
        STUDENT = "student", "Student"
        GUARDIAN = "guardian", "Authorized parent or guardian"
        ADMIN = "admin", "Authorized Amaris administrator"

    class State(models.TextChoices):
        PENDING = "pending", "Waiting for delivery"
        CLAIMED = "claimed", "Delivery claimed"
        SENT = "sent", "SMTP accepted"
        WITHHELD = "withheld", "Withheld"
        UNCERTAIN = "uncertain", "Delivery uncertain; do not automatically resend"

    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    asset = models.ForeignKey(
        "content.MathTutorAsset",
        on_delete=models.CASCADE,
        related_name="correction_ready_notices",
    )
    audience = models.CharField(max_length=8, choices=Audience.choices)
    state = models.CharField(max_length=9, choices=State.choices, default=State.PENDING)
    recipient_fingerprint = models.CharField(max_length=64, blank=True)
    guardian_authorization_id = models.UUIDField(null=True, blank=True)
    reason = models.CharField(max_length=32, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    available_at = models.DateTimeField()
    claim_at = models.DateTimeField(null=True, blank=True)
    sent_at = models.DateTimeField(null=True, blank=True)
    attempts = models.PositiveSmallIntegerField(default=0)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=("asset", "audience"), name="correction_notice_asset_audience"),
        ]
        indexes = [
            models.Index(fields=("state", "available_at"), name="correction_notice_due_idx"),
        ]

    def __str__(self):
        return f"{self.audience} correction notice ({self.state})"
