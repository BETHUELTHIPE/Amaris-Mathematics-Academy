"""Private academic observations, independent of payment and payout records."""

import uuid
from pathlib import Path

from django.conf import settings
from django.core.files.storage import storages
from django.core.validators import MaxValueValidator
from django.db import models

from .models import LiveClassBooking


def homework_storage():
    return storages["homework_primary"]


def homework_path(instance, filename):
    return f"homework/{uuid.uuid4().hex}{Path(filename).suffix.lower()}"


class TutorAcademicRecord(models.Model):
    class Attendance(models.TextChoices):
        ATTENDED = "attended", "Attended"
        MISSED = "missed", "Missed"
        EXCUSED = "excused", "Excused"

    class Homework(models.TextChoices):
        ASSIGNED = "assigned", "Assigned, not submitted"
        SUBMITTED = "submitted", "Submitted"

    booking = models.OneToOneField(LiveClassBooking, on_delete=models.PROTECT, related_name="academic_record")
    recorded_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, editable=False)
    attendance = models.CharField(max_length=12, choices=Attendance.choices, blank=True, default="")
    homework = models.CharField(max_length=12, choices=Homework.choices, blank=True, default="")
    score = models.PositiveSmallIntegerField(null=True, blank=True, validators=[MaxValueValidator(100)])
    homework_file = models.FileField(upload_to=homework_path, storage=homework_storage, blank=True)
    homework_original_name = models.CharField(max_length=255, blank=True)
    homework_submitted_at = models.DateTimeField(null=True, blank=True)
    homework_sha256 = models.CharField(max_length=64, blank=True)
    homework_primary_at = models.DateTimeField(null=True, blank=True)
    homework_backup_at = models.DateTimeField(null=True, blank=True)
    homework_backup_attempts = models.PositiveIntegerField(default=0)
    homework_backup_retry_at = models.DateTimeField(null=True, blank=True)
    zoom_joined_at = models.DateTimeField(null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=models.Q(score__isnull=True) | models.Q(score__lte=100),
                name="tutor_academic_score_range",
            ),
            models.CheckConstraint(
                condition=models.Q(attendance__in=("", "attended", "missed", "excused")),
                name="tutor_academic_attendance_valid",
            ),
            models.CheckConstraint(
                condition=models.Q(homework__in=("", "assigned", "submitted")),
                name="tutor_academic_homework_valid",
            ),
        ]


class TutorZoomPresence(models.Model):
    """Last matched Zoom host signal for an academy booking; no participant identifiers stored."""

    booking = models.OneToOneField(LiveClassBooking, on_delete=models.CASCADE, related_name="tutor_zoom_presence")
    tutor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    changed_at = models.DateTimeField()
    present = models.BooleanField()
