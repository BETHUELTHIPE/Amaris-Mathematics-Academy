import uuid

from django.db import models


class MathTutorAsset(models.Model):
    class Kind(models.TextChoices):
        SOURCE = "source", "Uploaded work"
        LESSON = "lesson", "Whiteboard lesson"

    class Status(models.TextChoices):
        PENDING = "pending", "Uploading"
        READY = "ready", "Ready"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    student = models.ForeignKey("content.StudentRecord", on_delete=models.PROTECT, related_name="math_tutor_assets")
    source = models.ForeignKey("self", null=True, blank=True, on_delete=models.PROTECT)
    kind = models.CharField(max_length=8, choices=Kind.choices)
    status = models.CharField(max_length=8, choices=Status.choices, default=Status.PENDING)
    grade = models.CharField(max_length=24)
    topic = models.CharField(max_length=100)
    key = models.CharField(max_length=400, unique=True)
    mime = models.CharField(max_length=36)
    byte_count = models.PositiveIntegerField()
    upload_id = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        indexes = [models.Index(fields=("student", "status", "-created_at"), name="math_asset_owner_ready_idx")]
