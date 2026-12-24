"""One private file sent straight from a browser to AWS S3, before a form claims it."""

import uuid

from django.db import models


class DirectUpload(models.Model):
    class Status(models.TextChoices):
        PENDING = "pending", "Waiting for the file"
        READY = "ready", "Checked, not used yet"
        CLAIMED = "claimed", "Used by a form"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    # "student:<uuid>", "tutor:<pk>", "applicant:<uuid>" or "admin:<pk>".
    owner = models.CharField(max_length=80)
    purpose = models.CharField(max_length=32)
    original_name = models.CharField(max_length=255)
    content_type = models.CharField(max_length=100)
    size_bytes = models.PositiveBigIntegerField()
    key = models.CharField(max_length=160, unique=True)
    upload_id = models.CharField(max_length=1024)
    sha256 = models.CharField(max_length=64, blank=True)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.PENDING)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        indexes = [
            models.Index(fields=("owner", "created_at"), name="direct_upload_owner_idx"),
            models.Index(fields=("created_at",), name="direct_upload_created_idx"),
        ]

    def __str__(self):
        return f"{self.purpose} {self.id}"
