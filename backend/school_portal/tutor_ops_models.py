"""Staff-only tutor operating records; no public serialization or IP storage."""

import uuid

from django.conf import settings
from django.db import models
from django.db.models import F, Q
from django.utils import timezone

PROFILE_STATUS = [("active", "Active"), ("suspended", "Suspended"), ("left", "Left")]
ACCESS_STATUS = [("login", "Login"), ("logout", "Logout")]
SESSION_STATUS = [
    ("scheduled", "Scheduled"),
    ("attended", "Attended"),
    ("missed", "Missed"),
    ("cancelled", "Cancelled"),
]
ACTOR_ROLE = [("tutor", "Tutor"), ("student", "Student"), ("admin", "Admin")]
CANCELLATION_CODE = [
    ("unavailable", "Unavailable"),
    ("rescheduled", "Rescheduled"),
    ("technical_issue", "Technical issue"),
    ("other_approved", "Other approved"),
]
ATTENDANCE_STATUS = [("present", "Present"), ("absent", "Absent"), ("late", "Late")]
HOURS_SOURCE = [("session", "Session"), ("manual", "Manual")]
APPROVAL_STATUS = [("pending", "Pending"), ("approved", "Approved"), ("rejected", "Rejected")]
LESSON_STATUS = [("draft", "Draft"), ("published", "Published"), ("archived", "Archived")]
CREATED_WITH = [("manual", "Manual"), ("chatgpt_assisted", "Chatgpt assisted")]
PROGRESS_STATUS = [("not_started", "Not started"), ("in_progress", "In progress"), ("completed", "Completed")]
VIDEO_STATUS = [("processing", "Processing"), ("ready", "Ready"), ("failed", "Failed")]


class SoftDeleteQuerySet(models.QuerySet):
    def active(self):
        return self.filter(deleted_at__isnull=True)

    def delete(self):
        if self.query.is_sliced:
            raise TypeError("Cannot soft-delete a sliced queryset.")
        now = timezone.now()
        count = self.active().update(deleted_at=now, updated_at=now)
        return count, {self.model._meta.label: count}


class TutorAuditModel(models.Model):
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    deleted_at = models.DateTimeField(null=True, blank=True, db_index=True)
    objects = SoftDeleteQuerySet.as_manager()

    class Meta:
        abstract = True

    def delete(self, using=None, keep_parents=False):
        if self._state.adding:
            raise ValueError("Cannot soft-delete an unsaved record.")
        from django.db import router

        using = using or router.db_for_write(type(self), instance=self)
        result = type(self).objects.using(using).filter(pk=self.pk).delete()
        self.refresh_from_db(using=using, fields=("deleted_at", "updated_at"))
        return result


class TutorProfile(TutorAuditModel):
    tutor_id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False, serialize=False)
    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="amaris_tutor_profile",
        limit_choices_to={"groups__name": "Tutors"},
    )
    name = models.CharField(max_length=150)
    surname = models.CharField(max_length=150)
    cell = models.CharField(max_length=32)
    email = models.EmailField(max_length=254)
    status = models.CharField(max_length=12, choices=PROFILE_STATUS, default="active")
    date_joined = models.DateTimeField(default=timezone.now)
    last_login_at = models.DateTimeField(null=True, blank=True)
    subjects = models.JSONField(default=list, blank=True)
    grades = models.JSONField(default=list, blank=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=Q(status__in=["active", "suspended", "left"]), name="tutor_profile_values_valid"
            ),
        ]

    def __str__(self):
        return f"{self.name} {self.surname}".strip()

    def clean(self):
        super().clean()
        from django.core.exceptions import ValidationError

        from .tutor_csv import normalized_cell

        if not normalized_cell(self.cell):
            raise ValidationError({"cell": "Enter an SA phone number in 0XX or +27 format."})
        for label in ("subjects", "grades"):
            value = getattr(self, label)
            if not isinstance(value, list) or any(not isinstance(x, str) or not x.strip() for x in value):
                raise ValidationError({label: "Provide a list of non-empty labels."})


class TutorAccessEvent(TutorAuditModel):
    event_id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False, serialize=False)
    tutor = models.ForeignKey("school_portal.TutorProfile", on_delete=models.PROTECT, related_name="access_events")
    legacy_event = models.OneToOneField("school_portal.ActivityEvent", on_delete=models.SET_NULL, null=True, blank=True)
    event_type = models.CharField(max_length=6, choices=ACCESS_STATUS)
    occurred_at = models.DateTimeField()

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=Q(event_type__in=["login", "logout"]), name="tutor_accessevent_values_valid"
            ),
        ]
        indexes = [models.Index(fields=("tutor", "occurred_at"), name="tutor_access_time_idx")]


class TutorAssignment(TutorAuditModel):
    assignment_id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False, serialize=False)
    tutor = models.ForeignKey("school_portal.TutorProfile", on_delete=models.PROTECT)
    student = models.ForeignKey("school_portal.LearnerEnrollment", on_delete=models.PROTECT)
    subject = models.CharField(max_length=120)
    grade = models.ForeignKey("school_portal.GradeLevel", on_delete=models.PROTECT)
    assigned_at = models.DateTimeField(default=timezone.now)
    unassigned_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=Q(unassigned_at__isnull=True) | Q(unassigned_at__gte=F("assigned_at")),
                name="tutor_assignment_dates_ordered",
            ),
            models.UniqueConstraint(
                fields=("tutor", "student", "subject", "grade"),
                condition=Q(unassigned_at__isnull=True, deleted_at__isnull=True),
                name="one_current_tutor_assignment",
            ),
        ]


class TutorSession(TutorAuditModel):
    session_id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False, serialize=False)
    tutor = models.ForeignKey("school_portal.TutorProfile", on_delete=models.PROTECT)
    subject = models.CharField(max_length=120)
    scheduled_start = models.DateTimeField()
    scheduled_end = models.DateTimeField()
    actual_start = models.DateTimeField(null=True, blank=True)
    actual_end = models.DateTimeField(null=True, blank=True)
    status = models.CharField(max_length=12, choices=SESSION_STATUS, default="scheduled")
    cancelled_by = models.CharField(max_length=8, choices=ACTOR_ROLE, blank=True)
    cancellation_code = models.CharField(max_length=24, choices=CANCELLATION_CODE, blank=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=Q(scheduled_end__gt=F("scheduled_start")), name="tutor_session_schedule_order"
            ),
            models.CheckConstraint(
                condition=Q(actual_end__isnull=True)
                | (Q(actual_start__isnull=False) & Q(actual_end__gte=F("actual_start"))),
                name="tutor_session_actual_order",
            ),
            models.CheckConstraint(
                condition=(
                    Q(
                        status="cancelled",
                        cancelled_by__in=["tutor", "student", "admin"],
                        cancellation_code__in=["unavailable", "rescheduled", "technical_issue", "other_approved"],
                    )
                    | (~Q(status="cancelled") & Q(cancelled_by="", cancellation_code=""))
                ),
                name="tutor_session_fixed_cancellation",
            ),
            models.CheckConstraint(
                condition=Q(status__in=["scheduled", "attended", "missed", "cancelled"]),
                name="tutor_session_values_valid",
            ),
        ]
        indexes = [models.Index(fields=("tutor", "scheduled_start"), name="tutor_session_time_idx")]


class TutorAttendance(TutorAuditModel):
    attendance_id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False, serialize=False)
    session = models.ForeignKey("school_portal.TutorSession", on_delete=models.PROTECT)
    student = models.ForeignKey("school_portal.LearnerEnrollment", on_delete=models.PROTECT)
    present = models.CharField(max_length=8, choices=ATTENDANCE_STATUS)
    marked_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    marked_at = models.DateTimeField(default=timezone.now)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=("session", "student"),
                condition=Q(deleted_at__isnull=True),
                name="one_tutor_attendance_per_student",
            ),
            models.CheckConstraint(
                condition=Q(present__in=["present", "absent", "late"]), name="tutor_attendance_values_valid"
            ),
        ]


class TutorHours(TutorAuditModel):
    hours_id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False, serialize=False)
    tutor = models.ForeignKey("school_portal.TutorProfile", on_delete=models.PROTECT)
    session = models.ForeignKey("school_portal.TutorSession", on_delete=models.PROTECT, null=True, blank=True)
    date = models.DateField()
    minutes = models.PositiveSmallIntegerField()
    source = models.CharField(max_length=8, choices=HOURS_SOURCE)
    approval_status = models.CharField(max_length=10, choices=APPROVAL_STATUS, default="pending")
    approved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+", null=True, blank=True
    )
    approved_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=Q(minutes__gt=0) & Q(minutes__lte=1440), name="tutor_hours_minutes_in_range"
            ),
            models.CheckConstraint(
                condition=Q(source="session", session__isnull=False) | Q(source="manual", session__isnull=True),
                name="tutor_hours_source_matches_session",
            ),
            models.CheckConstraint(
                condition=Q(approval_status="pending", approved_by__isnull=True, approved_at__isnull=True)
                | Q(approval_status__in=["approved", "rejected"], approved_by__isnull=False, approved_at__isnull=False),
                name="tutor_hours_decision_audited",
            ),
        ]
        indexes = [models.Index(fields=("tutor", "date"), name="tutor_hours_date_idx")]

    def clean(self):
        super().clean()
        from django.core.exceptions import ValidationError

        if self.session is not None and self.session.tutor_id != self.tutor_id:
            raise ValidationError({"session": "The session belongs to a different tutor."})


class TutorLesson(TutorAuditModel):
    lesson_id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False, serialize=False)
    tutor = models.ForeignKey("school_portal.TutorProfile", on_delete=models.PROTECT)
    title = models.CharField(max_length=240)
    subject = models.CharField(max_length=120)
    grade = models.ForeignKey("school_portal.GradeLevel", on_delete=models.PROTECT)
    status = models.CharField(max_length=10, choices=LESSON_STATUS, default="draft")
    published_at = models.DateTimeField(null=True, blank=True)
    created_with = models.CharField(max_length=24, choices=CREATED_WITH, default="manual")
    source_reference = models.CharField(max_length=500, blank=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=~Q(status="published") | Q(published_at__isnull=False), name="tutor_lesson_published_has_date"
            ),
            models.CheckConstraint(
                condition=Q(status__in=["draft", "published", "archived"]), name="tutor_lesson_values_valid"
            ),
        ]


class TutorStudentProgress(TutorAuditModel):
    progress_id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False, serialize=False)
    student = models.ForeignKey("school_portal.LearnerEnrollment", on_delete=models.PROTECT)
    lesson = models.ForeignKey("school_portal.TutorLesson", on_delete=models.PROTECT)
    status = models.CharField(max_length=12, choices=PROGRESS_STATUS, default="not_started")
    score = models.DecimalField(max_digits=5, decimal_places=2, null=True, blank=True)
    time_spent_seconds = models.PositiveIntegerField(default=0)
    last_activity_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=("student", "lesson"),
                condition=Q(deleted_at__isnull=True),
                name="one_current_learner_lesson_progress",
            ),
            models.CheckConstraint(
                condition=Q(score__isnull=True) | Q(score__gte=0, score__lte=100),
                name="tutor_progress_score_percentage",
            ),
            models.CheckConstraint(
                condition=Q(status__in=["not_started", "in_progress", "completed"]),
                name="tutor_studentprogress_values_valid",
            ),
        ]


class TutorVideo(TutorAuditModel):
    video_id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False, serialize=False)
    lesson = models.ForeignKey("school_portal.TutorLesson", on_delete=models.PROTECT)
    tutor = models.ForeignKey("school_portal.TutorProfile", on_delete=models.PROTECT)
    s3_key = models.CharField(max_length=1024)
    duration_seconds = models.PositiveIntegerField(null=True, blank=True)
    status = models.CharField(max_length=12, choices=VIDEO_STATUS, default="processing")
    uploaded_at = models.DateTimeField(default=timezone.now)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=~Q(status="ready") | (Q(duration_seconds__isnull=False) & Q(duration_seconds__gt=0)),
                name="tutor_ready_video_duration",
            ),
            models.CheckConstraint(
                condition=Q(status__in=["processing", "ready", "failed"]), name="tutor_video_values_valid"
            ),
        ]

    def clean(self):
        super().clean()
        from django.core.exceptions import ValidationError

        if self.lesson_id and self.lesson.tutor_id != self.tutor_id:
            raise ValidationError({"lesson": "The lesson belongs to a different tutor."})
        key = self.s3_key
        if key.startswith("/") or "://" in key or any(p in {"", ".", ".."} for p in key.split("/")):
            raise ValidationError({"s3_key": "Use a private S3 object key, not a URL."})


class TutorClassActivity(TutorAuditModel):
    activity_id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False, serialize=False)
    lesson = models.ForeignKey("school_portal.TutorLesson", on_delete=models.PROTECT)
    tutor = models.ForeignKey("school_portal.TutorProfile", on_delete=models.PROTECT)
    question_count = models.PositiveIntegerField()
    published_at = models.DateTimeField(null=True, blank=True)
    source_reference = models.CharField(max_length=500, blank=True)

    class Meta:
        constraints = [
            models.CheckConstraint(condition=Q(question_count__gt=0), name="tutor_activity_has_question"),
        ]

    def clean(self):
        super().clean()
        from django.core.exceptions import ValidationError

        if self.lesson_id and self.lesson.tutor_id != self.tutor_id:
            raise ValidationError({"lesson": "The lesson belongs to a different tutor."})


class TutorMarkedWork(TutorAuditModel):
    submission_id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False, serialize=False)
    student = models.ForeignKey("school_portal.LearnerEnrollment", on_delete=models.PROTECT)
    tutor = models.ForeignKey("school_portal.TutorProfile", on_delete=models.PROTECT)
    marked_at = models.DateTimeField(default=timezone.now)
    score = models.DecimalField(max_digits=5, decimal_places=2)
    feedback_reference = models.CharField(max_length=240, blank=True)

    class Meta:
        constraints = [
            models.CheckConstraint(condition=Q(score__gte=0, score__lte=100), name="tutor_marked_score_percentage"),
        ]
