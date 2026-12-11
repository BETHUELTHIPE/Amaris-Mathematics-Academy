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


class StudentChurnFollowup(models.Model):
    student = models.ForeignKey("content.StudentRecord", on_delete=models.CASCADE, related_name="churn_followups")
    created_at = models.DateTimeField(auto_now_add=True)
    deliver_after = models.DateTimeField()
    student_sent_at = models.DateTimeField(null=True)
    admin_sent_at = models.DateTimeField(null=True)
    closed_at = models.DateTimeField(null=True)
    last_attempt_at = models.DateTimeField(null=True)
    message = models.JSONField(default=dict, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=("student",),
                condition=Q(closed_at__isnull=True, student_sent_at__isnull=True),
                name="churn_followup_one_pending",
            ),
        ]
        indexes = [models.Index(fields=("closed_at", "deliver_after"), name="churn_followup_pending_idx")]
