"""Private personnel forms; no form automatically modifies tutor access or bookings."""

import uuid

from django.conf import settings
from django.db import models
from django.utils import timezone


class TutorPersonnelRecord(models.Model):
    class Kind(models.TextChoices):
        CONTRACT = "contract", "Employment agreement"
        LEAVE = "leave", "Leave request"
        RESIGNATION = "resignation", "Resignation notice"

    class Status(models.TextChoices):
        OFFERED = "offered", "Awaiting acceptance"
        ACCEPTED = "accepted", "Accepted by tutor"
        SUBMITTED = "submitted", "Submitted for review"
        APPROVED = "approved", "Approved / acknowledged"
        DECLINED = "declined", "Declined"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    tutor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    kind = models.CharField(max_length=16, choices=Kind.choices)
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.OFFERED)
    body = models.TextField(max_length=12000)
    start_date = models.DateField(null=True, blank=True)
    end_date = models.DateField(null=True, blank=True)
    signed_name = models.CharField(max_length=160, blank=True, editable=False)
    tutor_email = models.EmailField(blank=True, editable=False)
    created_at = models.DateTimeField(default=timezone.now, editable=False)
    submitted_at = models.DateTimeField(null=True, blank=True, editable=False)
    reviewed_at = models.DateTimeField(null=True, blank=True, editable=False)
    reviewed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="+", editable=False
    )
    issued_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="+", editable=False
    )
    pdf = models.BinaryField(null=True, blank=True, editable=False)
    sha256 = models.CharField(max_length=64, blank=True, editable=False)
    primary_at = models.DateTimeField(null=True, blank=True, editable=False)
    backup_at = models.DateTimeField(null=True, blank=True, editable=False)
    emailed_at = models.DateTimeField(null=True, blank=True, editable=False)
    attempts = models.PositiveIntegerField(default=0, editable=False)
    retry_at = models.DateTimeField(default=timezone.now, db_index=True, editable=False)

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "Tutor personnel form"
        verbose_name_plural = "Tutor personnel forms"

    def __str__(self):
        return f"AMARIS-HR-{self.id.hex[:12].upper()}"

    @property
    def document_key(self):
        return f"personnel/{self.id.hex}.pdf"
