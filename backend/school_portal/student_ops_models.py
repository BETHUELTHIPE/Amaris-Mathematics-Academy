"""School learner operations. Activity tables point to opaque learner IDs only."""

import uuid

from django.db import models
from django.db.models import F, Q
from django.utils import timezone

from .tutor_ops_models import TutorAuditModel

OVERRIDE = [("suspended", "Suspended"), ("left", "Left")]
ACCESS = [("login", "Login"), ("logout", "Logout")]
DEVICE = [("web", "Web"), ("mobile", "Mobile")]
VIDEO_PHASE = [("started", "Started"), ("paused", "Paused"), ("finished", "Finished")]
ATTEMPT_STATUS = [("in_progress", "In progress"), ("submitted", "Submitted"), ("completed", "Completed")]


class StudentActivityProfile(TutorAuditModel):
    student = models.OneToOneField(
        "school_portal.LearnerEnrollment",
        on_delete=models.PROTECT,
        primary_key=True,
        serialize=False,
        related_name="activity_profile",
    )
    status_override = models.CharField(max_length=10, choices=OVERRIDE, blank=True)
    last_login_at = models.DateTimeField(null=True, blank=True)

    def __str__(self):
        return str(self.student_id)

    @property
    def name(self):
        return self.student.first_name

    @property
    def surname(self):
        return self.student.last_name

    @property
    def email(self):
        return self.student.learner_email or ""

    @property
    def date_of_birth(self):
        return self.student.date_of_birth

    @property
    def grade(self):
        return self.student.grade

    @property
    def exam_body(self):
        return self.student.school.exam_body

    @property
    def institution_id(self):
        return self.student.school_id

    @property
    def date_joined(self):
        return self.student.created_at

    def consent_snapshot(self, as_of=None):
        from .validation import is_minor

        student = self.student
        if is_minor(student.date_of_birth, as_of=as_of or timezone.localdate()):
            upload = student.upload
            if not (
                upload.school_id == student.school_id
                and upload.confirmed_at
                and upload.confirmed_by_id
                and upload.consent_at
                and upload.consent_version
            ):
                return "pending", None, None
            return "guardian_confirmed", upload.confirmed_by_id, upload.consent_at
        if student.adult_consent_at and student.adult_consent_version:
            return "adult_confirmed", student.account_id, student.adult_consent_at
        return "pending", None, None

    def payment_snapshot(self, as_of=None):
        as_of = as_of or timezone.now()
        invoice = (
            self.student.invoice_seats.filter(
                invoice__paid_at__lte=as_of,
                invoice__settlement__isnull=False,
                invoice__school_id=self.student.school_id,
                invoice__coverage_until__gt=as_of,
            )
            .order_by("-invoice__coverage_until", "-invoice__paid_at")
            .values_list("invoice__coverage_until", "invoice__sponsor_id")
            .first()
        )
        coverage_until, sponsor_id = invoice or (None, None)
        if self.deleted_at:
            status = "left"
        elif self.status_override in {"left", "suspended"}:
            status = self.status_override
        elif self.student.account is not None and not self.student.account.is_active:
            status = "suspended"
        else:
            status = "active" if coverage_until and self.student.account_id else "pending_payment"
        return status, coverage_until, sponsor_id


class StudentAccessEvent(TutorAuditModel):
    event_id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False, serialize=False)
    student = models.ForeignKey("school_portal.LearnerEnrollment", on_delete=models.PROTECT)
    source_event = models.OneToOneField("school_portal.ActivityEvent", on_delete=models.PROTECT)
    event_type = models.CharField(max_length=6, choices=ACCESS)
    occurred_at = models.DateTimeField()
    device_type = models.CharField(max_length=6, choices=DEVICE, blank=True)

    class Meta:
        constraints = [
            models.CheckConstraint(condition=Q(event_type__in=["login", "logout"]), name="student_access_valid_type"),
        ]
        indexes = [models.Index(fields=("student", "occurred_at"), name="student_access_when_idx")]


class StudentLessonView(TutorAuditModel):
    view_id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False, serialize=False)
    student = models.ForeignKey("school_portal.LearnerEnrollment", on_delete=models.PROTECT)
    lesson = models.ForeignKey("school_portal.TutorLesson", on_delete=models.PROTECT, null=True, blank=True)
    academy_lesson = models.ForeignKey("content.Lesson", on_delete=models.PROTECT, null=True, blank=True)
    source_event = models.OneToOneField("school_portal.ActivityEvent", on_delete=models.PROTECT)
    opened_at = models.DateTimeField()
    duration_seconds = models.PositiveIntegerField(null=True, blank=True)

    class Meta:
        indexes = [models.Index(fields=("student", "opened_at"), name="student_lesson_when_idx")]
        constraints = [
            models.CheckConstraint(
                condition=Q(lesson__isnull=False, academy_lesson__isnull=True)
                | Q(lesson__isnull=True, academy_lesson__isnull=False),
                name="student_view_one_lesson_source",
            )
        ]


class StudentVideoEvent(TutorAuditModel):
    video_view_id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False, serialize=False)
    student = models.ForeignKey("school_portal.LearnerEnrollment", on_delete=models.PROTECT)
    video = models.ForeignKey("school_portal.TutorVideo", on_delete=models.PROTECT)
    lesson = models.ForeignKey("school_portal.TutorLesson", on_delete=models.PROTECT)
    event = models.CharField(max_length=10, choices=VIDEO_PHASE)
    watched_seconds = models.PositiveIntegerField(default=0)
    occurred_at = models.DateTimeField()

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=Q(event__in=["started", "paused", "finished"]), name="student_video_phase_valid"
            ),
        ]
        indexes = [models.Index(fields=("student", "occurred_at"), name="student_video_when_idx")]

    @property
    def percentage_watched(self):
        if not self.video.duration_seconds:
            return None
        from decimal import Decimal

        return min(Decimal(100), (Decimal(self.watched_seconds) * 100 / self.video.duration_seconds)).quantize(
            Decimal("0.01")
        )

    def clean(self):
        super().clean()
        from django.core.exceptions import ValidationError

        if self.video_id and self.video.lesson_id != self.lesson_id:
            raise ValidationError({"lesson": "The video belongs to a different lesson."})


class StudentActivityAttempt(TutorAuditModel):
    attempt_id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False, serialize=False)
    student = models.ForeignKey("school_portal.LearnerEnrollment", on_delete=models.PROTECT)
    activity = models.ForeignKey("school_portal.TutorClassActivity", on_delete=models.PROTECT)
    lesson = models.ForeignKey("school_portal.TutorLesson", on_delete=models.PROTECT)
    attempt_number = models.PositiveSmallIntegerField()
    started_at = models.DateTimeField()
    submitted_at = models.DateTimeField(null=True, blank=True)
    status = models.CharField(max_length=12, choices=ATTEMPT_STATUS, default="in_progress")
    score = models.DecimalField(max_digits=8, decimal_places=2, null=True, blank=True)
    max_score = models.DecimalField(max_digits=8, decimal_places=2)
    time_spent_seconds = models.PositiveIntegerField(default=0)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=("student", "activity", "attempt_number"), name="student_activity_attempt_number"
            ),
            models.CheckConstraint(
                condition=Q(attempt_number__gt=0, max_score__gt=0)
                & (Q(score__isnull=True) | Q(score__gte=0, score__lte=F("max_score"))),
                name="student_attempt_scores_valid",
            ),
            models.CheckConstraint(
                condition=Q(submitted_at__isnull=True, status="in_progress")
                | Q(submitted_at__gte=F("started_at"), status__in=["submitted", "completed"]),
                name="student_attempt_submission_order",
            ),
        ]

    def clean(self):
        super().clean()
        from django.core.exceptions import ValidationError

        if self.activity_id and self.activity.lesson_id != self.lesson_id:
            raise ValidationError({"lesson": "The activity belongs to a different lesson."})


class StudentAssessment(TutorAuditModel):
    assessment_id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False, serialize=False)
    student = models.ForeignKey("school_portal.LearnerEnrollment", on_delete=models.PROTECT)
    paper_reference = models.CharField(max_length=500)
    started_at = models.DateTimeField()
    submitted_at = models.DateTimeField(null=True, blank=True)
    score = models.DecimalField(max_digits=8, decimal_places=2, null=True, blank=True)
    max_score = models.DecimalField(max_digits=8, decimal_places=2)
    time_taken_seconds = models.PositiveIntegerField(default=0)
    status = models.CharField(max_length=12, choices=ATTEMPT_STATUS, default="in_progress")

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=Q(max_score__gt=0) & (Q(score__isnull=True) | Q(score__gte=0, score__lte=F("max_score"))),
                name="student_assessment_scores_valid",
            ),
            models.CheckConstraint(
                condition=Q(submitted_at__isnull=True, status="in_progress")
                | Q(submitted_at__gte=F("started_at"), status__in=["submitted", "completed"]),
                name="student_assessment_submission_order",
            ),
        ]

    @property
    def percentage(self):
        if self.score is None or not self.max_score:
            return None
        from decimal import Decimal

        return (self.score * 100 / self.max_score).quantize(Decimal("0.01"))


class StudentActivityUpload(TutorAuditModel):
    upload_id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False, serialize=False)
    student = models.ForeignKey("school_portal.LearnerEnrollment", on_delete=models.PROTECT)
    file_type = models.CharField(max_length=100)
    s3_key = models.CharField(max_length=1024)
    uploaded_at = models.DateTimeField(default=timezone.now)
    linked_activity = models.ForeignKey(
        "school_portal.TutorClassActivity", on_delete=models.PROTECT, null=True, blank=True
    )

    def clean(self):
        super().clean()
        from django.core.exceptions import ValidationError

        key = self.s3_key
        if key.startswith("/") or "://" in key or any(x in {"", ".", ".."} for x in key.split("/")):
            raise ValidationError({"s3_key": "Use a private S3 key, not a URL."})
