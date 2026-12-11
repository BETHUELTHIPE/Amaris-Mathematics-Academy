from django.conf import settings
from django.db import models
from django.db.models import Q


class ChurnSnapshot(models.Model):
    window_start = models.DateTimeField(unique=True)
    captured_at = models.DateTimeField(db_index=True)
    summary = models.JSONField(default=dict)


class ChurnAssessment(models.Model):
    class Band(models.TextChoices):
        HIGH = "high", "High risk"
        WATCH = "watch", "Watch"
        CLEAR = "clear", "No signals"

    snapshot = models.ForeignKey(ChurnSnapshot, on_delete=models.CASCADE, related_name="assessments")
    student = models.ForeignKey("content.StudentRecord", on_delete=models.CASCADE, null=True)
    tutor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, null=True)
    band = models.CharField(max_length=8, choices=Band.choices)
    score = models.PositiveSmallIntegerField()
    signals = models.JSONField(default=list)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=Q(student__isnull=False, tutor__isnull=True) | Q(student__isnull=True, tutor__isnull=False),
                name="churn_assessment_one_account",
            ),
            models.CheckConstraint(condition=Q(score__lte=100), name="churn_assessment_score_max"),
            models.UniqueConstraint(fields=("snapshot", "student"), name="churn_snapshot_student_unique"),
            models.UniqueConstraint(fields=("snapshot", "tutor"), name="churn_snapshot_tutor_unique"),
        ]
        indexes = [models.Index(fields=("snapshot", "band", "-score"), name="churn_snapshot_band_idx")]
