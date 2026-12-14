from django.db import migrations

import uuid

from django.db import models
from django.db.models import F, Q
from django.utils import timezone

OVERRIDE = [["suspended","Suspended"],["left","Left"]]
ACCESS = [["login","Login"],["logout","Logout"]]
DEVICE = [["web","Web"],["mobile","Mobile"]]
VIDEO_PHASE = [["started","Started"],["paused","Paused"],["finished","Finished"]]
ATTEMPT_STATUS = [["in_progress","In progress"],["submitted","Submitted"],["completed","Completed"]]

NAMES = ["StudentActivityProfile","StudentAccessEvent","StudentLessonView","StudentVideoEvent","StudentActivityAttempt","StudentAssessment","StudentActivityUpload"]


def protect(apps, schema_editor):
    if schema_editor.connection.vendor != "postgresql":
        return
    quote = schema_editor.quote_name
    with schema_editor.connection.cursor() as cursor:
        cursor.execute("SELECT rolname FROM pg_roles WHERE rolname IN ('anon', 'authenticated')")
        roles = ["PUBLIC", *(quote(role) for (role,) in cursor.fetchall())]
        for name in NAMES:
            table = quote(apps.get_model("school_portal", name)._meta.db_table)
            schema_editor.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
            for role in roles:
                schema_editor.execute(f"REVOKE ALL ON TABLE {table} FROM {role}")


class Migration(migrations.Migration):
    dependencies = [("school_portal", "0015_tutor_operations")]

    operations = [
        migrations.CreateModel(
            name="StudentActivityProfile",
            fields=[
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("deleted_at", models.DateTimeField(null=True, blank=True, db_index=True)),
                ("student", models.OneToOneField("school_portal.LearnerEnrollment", on_delete=models.PROTECT, primary_key=True, serialize=False, related_name="activity_profile")),
                ("status_override", models.CharField(max_length=10, choices=OVERRIDE, blank=True)),
                ("last_login_at", models.DateTimeField(null=True, blank=True)),
            ],
        ),
        migrations.CreateModel(
            name="StudentAccessEvent",
            fields=[
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("deleted_at", models.DateTimeField(null=True, blank=True, db_index=True)),
                ("event_id", models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False, serialize=False)),
                ("student", models.ForeignKey("school_portal.LearnerEnrollment", on_delete=models.PROTECT)),
                ("source_event", models.OneToOneField("school_portal.ActivityEvent", on_delete=models.PROTECT)),
                ("event_type", models.CharField(max_length=6, choices=ACCESS)),
                ("occurred_at", models.DateTimeField()),
                ("device_type", models.CharField(max_length=6, choices=DEVICE, blank=True)),
            ],
            options={"constraints": [models.CheckConstraint(condition=Q(event_type__in=["login", "logout"]), name="student_access_valid_type")], "indexes": [models.Index(fields=("student", "occurred_at"), name="student_access_when_idx")]},
        ),
        migrations.CreateModel(
            name="StudentLessonView",
            fields=[
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("deleted_at", models.DateTimeField(null=True, blank=True, db_index=True)),
                ("view_id", models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False, serialize=False)),
                ("student", models.ForeignKey("school_portal.LearnerEnrollment", on_delete=models.PROTECT)),
                ("lesson", models.ForeignKey("school_portal.TutorLesson", on_delete=models.PROTECT, null=True, blank=True)),
                ("academy_lesson", models.ForeignKey("content.Lesson", on_delete=models.PROTECT, null=True, blank=True)),
                ("source_event", models.OneToOneField("school_portal.ActivityEvent", on_delete=models.PROTECT)),
                ("opened_at", models.DateTimeField()),
                ("duration_seconds", models.PositiveIntegerField(null=True, blank=True)),
            ],
            options={"constraints": [models.CheckConstraint(condition=Q(lesson__isnull=False, academy_lesson__isnull=True) | Q(lesson__isnull=True, academy_lesson__isnull=False), name="student_view_one_lesson_source")], "indexes": [models.Index(fields=("student", "opened_at"), name="student_lesson_when_idx")]},
        ),
        migrations.CreateModel(
            name="StudentVideoEvent",
            fields=[
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("deleted_at", models.DateTimeField(null=True, blank=True, db_index=True)),
                ("video_view_id", models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False, serialize=False)),
                ("student", models.ForeignKey("school_portal.LearnerEnrollment", on_delete=models.PROTECT)),
                ("video", models.ForeignKey("school_portal.TutorVideo", on_delete=models.PROTECT)),
                ("lesson", models.ForeignKey("school_portal.TutorLesson", on_delete=models.PROTECT)),
                ("event", models.CharField(max_length=10, choices=VIDEO_PHASE)),
                ("watched_seconds", models.PositiveIntegerField(default=0)),
                ("occurred_at", models.DateTimeField()),
            ],
            options={"constraints": [models.CheckConstraint(condition=Q(event__in=["started", "paused", "finished"]), name="student_video_phase_valid")], "indexes": [models.Index(fields=("student", "occurred_at"), name="student_video_when_idx")]},
        ),
        migrations.CreateModel(
            name="StudentActivityAttempt",
            fields=[
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("deleted_at", models.DateTimeField(null=True, blank=True, db_index=True)),
                ("attempt_id", models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False, serialize=False)),
                ("student", models.ForeignKey("school_portal.LearnerEnrollment", on_delete=models.PROTECT)),
                ("activity", models.ForeignKey("school_portal.TutorClassActivity", on_delete=models.PROTECT)),
                ("lesson", models.ForeignKey("school_portal.TutorLesson", on_delete=models.PROTECT)),
                ("attempt_number", models.PositiveSmallIntegerField()),
                ("started_at", models.DateTimeField()),
                ("submitted_at", models.DateTimeField(null=True, blank=True)),
                ("status", models.CharField(max_length=12, choices=ATTEMPT_STATUS, default="in_progress")),
                ("score", models.DecimalField(max_digits=8, decimal_places=2, null=True, blank=True)),
                ("max_score", models.DecimalField(max_digits=8, decimal_places=2)),
                ("time_spent_seconds", models.PositiveIntegerField(default=0)),
            ],
            options={"constraints": [models.UniqueConstraint(fields=("student", "activity", "attempt_number"), name="student_activity_attempt_number"), models.CheckConstraint(condition=Q(attempt_number__gt=0, max_score__gt=0) & (Q(score__isnull=True) | Q(score__gte=0, score__lte=F("max_score"))), name="student_attempt_scores_valid"), models.CheckConstraint(condition=Q(submitted_at__isnull=True, status="in_progress") | Q(submitted_at__gte=F("started_at"), status__in=["submitted", "completed"]), name="student_attempt_submission_order")]},
        ),
        migrations.CreateModel(
            name="StudentAssessment",
            fields=[
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("deleted_at", models.DateTimeField(null=True, blank=True, db_index=True)),
                ("assessment_id", models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False, serialize=False)),
                ("student", models.ForeignKey("school_portal.LearnerEnrollment", on_delete=models.PROTECT)),
                ("paper_reference", models.CharField(max_length=500)),
                ("started_at", models.DateTimeField()),
                ("submitted_at", models.DateTimeField(null=True, blank=True)),
                ("score", models.DecimalField(max_digits=8, decimal_places=2, null=True, blank=True)),
                ("max_score", models.DecimalField(max_digits=8, decimal_places=2)),
                ("time_taken_seconds", models.PositiveIntegerField(default=0)),
                ("status", models.CharField(max_length=12, choices=ATTEMPT_STATUS, default="in_progress")),
            ],
            options={"constraints": [models.CheckConstraint(condition=Q(max_score__gt=0) & (Q(score__isnull=True) | Q(score__gte=0, score__lte=F("max_score"))), name="student_assessment_scores_valid"), models.CheckConstraint(condition=Q(submitted_at__isnull=True, status="in_progress") | Q(submitted_at__gte=F("started_at"), status__in=["submitted", "completed"]), name="student_assessment_submission_order")]},
        ),
        migrations.CreateModel(
            name="StudentActivityUpload",
            fields=[
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("deleted_at", models.DateTimeField(null=True, blank=True, db_index=True)),
                ("upload_id", models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False, serialize=False)),
                ("student", models.ForeignKey("school_portal.LearnerEnrollment", on_delete=models.PROTECT)),
                ("file_type", models.CharField(max_length=100)),
                ("s3_key", models.CharField(max_length=1024)),
                ("uploaded_at", models.DateTimeField(default=timezone.now)),
                ("linked_activity", models.ForeignKey("school_portal.TutorClassActivity", on_delete=models.PROTECT, null=True, blank=True)),
            ],
        ),
        migrations.RunPython(protect, migrations.RunPython.noop),
    ]
