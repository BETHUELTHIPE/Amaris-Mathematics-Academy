import uuid

from django.db import models


class MathTutorActivity(models.Model):
    class Status(models.TextChoices):
        OPEN = "open", "In progress"
        FINAL = "final", "Marked"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    student = models.ForeignKey("content.StudentRecord", on_delete=models.PROTECT, related_name="math_activities")
    photo = models.OneToOneField("content.MathTutorAsset", null=True, blank=True, on_delete=models.PROTECT)
    submitted_photo = models.OneToOneField(
        "content.MathTutorAsset",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="submitted_activity",
    )
    writing_at = models.DateTimeField(null=True, blank=True)
    submitted_at = models.DateTimeField(null=True, blank=True)
    completed_at = models.DateTimeField(null=True, blank=True)
    attempt = models.UUIDField()
    day = models.DateField()
    slot = models.PositiveSmallIntegerField()
    track = models.CharField(max_length=32)
    level = models.CharField(max_length=2)
    topic = models.CharField(max_length=32)
    started_at = models.DateTimeField()
    deadline_at = models.DateTimeField()
    marked_at = models.DateTimeField(null=True, blank=True)
    corrections_at = models.DateTimeField(null=True, blank=True)
    status = models.CharField(max_length=8, choices=Status.choices, default=Status.OPEN)
    rubric = models.JSONField()
    readings = models.JSONField(default=list)
    earned_marks = models.PositiveSmallIntegerField(null=True, blank=True)
    possible_marks = models.PositiveSmallIntegerField(default=5)

    class Meta:
        indexes = [models.Index(fields=("started_at",), name="math_activity_started_idx")]
        constraints = [
            models.UniqueConstraint(fields=("student", "day", "slot"), name="math_activity_day_slot"),
            models.UniqueConstraint(fields=("student", "attempt"), name="math_activity_attempt"),
            models.CheckConstraint(condition=models.Q(slot__range=(1, 5)), name="math_activity_slot_limit"),
            models.CheckConstraint(
                condition=(
                    models.Q(submitted_at__isnull=True, submitted_photo__isnull=True)
                    | models.Q(
                        submitted_at__isnull=False,
                        submitted_photo__isnull=False,
                        submitted_at__gte=models.F("started_at"),
                        submitted_at__lte=models.F("deadline_at"),
                    )
                ),
                name="math_activity_valid_submission",
            ),
            models.CheckConstraint(
                condition=(
                    models.Q(status="open", earned_marks__isnull=True, marked_at__isnull=True)
                    | models.Q(
                        status="final",
                        earned_marks__isnull=False,
                        earned_marks__lte=models.F("possible_marks"),
                        marked_at__isnull=False,
                    )
                ),
                name="math_activity_final_marks",
            ),
        ]
