from datetime import date, timedelta

from django.contrib.auth import get_user_model
from django.db import connection
from django.test import TestCase, override_settings
from django.utils import timezone

from .activity import ActivityLogger
from .models import GradeLevel, Institution, LearnerEnrollment, UploadJob
from .student_ops_models import StudentAccessEvent, StudentActivityProfile, StudentLessonView
from .student_ops_services import project_student_activity, subject_progress
from .tutor_ops_models import TutorAssignment, TutorLesson, TutorProfile


@override_settings(
    SCHOOLS_ACTIVITY_ENABLED=True, SCHOOLS_DEPLOYMENT_ENV="staging", SCHOOLS_SYNTHETIC_ACTIVITY_ONLY=True
)
class StudentOperationsTests(TestCase):
    def setUp(self):
        self.when = timezone.now()
        user = get_user_model()
        self.office = user.objects.create_user(username="student-ops-office", email="office@example.test")
        self.student = user.objects.create_user(username="student-ops-test", email="student@example.test")
        self.grade = GradeLevel.objects.filter(exam_body="CET", active=True).first()
        school = Institution.objects.create(
            name="Student operations test",
            identifier="512345678",
            exam_body="CET",
            province="GP",
            admin_email=self.office.email,
            address="Test location",
            admin_name="Fixture office",
            admin_cell="+27710000000",
            approved_at=self.when,
            exam_body_verified_at=self.when,
        )
        upload = UploadJob.objects.create(
            school=school,
            uploaded_by=self.office,
            status=UploadJob.Status.SUCCEEDED,
            original_filename="fixture.csv",
            sha256="a" * 64,
            consent_version="fixture",
            consent_at=self.when,
            confirmed_by=self.office,
            confirmed_at=self.when,
        )
        self.learner = LearnerEnrollment.objects.create(
            school=school,
            upload=upload,
            grade=self.grade,
            account=self.student,
            first_name="Test",
            last_name="Learner",
            learner_email=self.student.email,
            date_of_birth=date(1998, 3, 2),
            minor_on_upload=False,
            adult_consent_at=self.when,
            adult_consent_version="fixture",
        )

    def test_auth_audit_uses_opaque_id_and_projects_once(self):
        access = ActivityLogger.learner_session(user=self.student, event_type="login")
        self.assertIsNotNone(access)
        mirror = project_student_activity(access)
        self.assertEqual(mirror.student_id, self.learner.pk)
        self.assertEqual(StudentAccessEvent.objects.count(), 1)
        ActivityLogger.learner_session(user=self.student, event_type="logout")
        self.assertEqual(StudentAccessEvent.objects.count(), 2)
        profile = StudentActivityProfile.objects.get(student=self.learner)
        self.assertEqual(profile.last_login_at, access.occurred_at)
        self.assertEqual(profile.consent_snapshot()[0], "adult_confirmed")
        self.assertEqual(profile.payment_snapshot(), ("pending_payment", None, None))
        names = {f.name for f in StudentAccessEvent._meta.fields}
        self.assertFalse({"email", "name", "ip_address"} & names)

    def test_only_assigned_published_lesson_feeds_subject_summary(self):
        tutor_user = get_user_model().objects.create_user(username="student-ops-teacher", email="teacher@example.test")
        tutor = TutorProfile.objects.create(
            user=tutor_user, name="Test", surname="Tutor", cell="0710000000", email=tutor_user.email
        )
        lesson = TutorLesson.objects.create(
            tutor=tutor,
            title="Test algebra",
            subject="Mathematics",
            grade=self.grade,
            status="published",
            published_at=self.when - timedelta(minutes=1),
        )
        early = ActivityLogger.learner(
            user=self.student,
            learner=self.learner,
            event_type="lesson_opened",
            object_ref=lesson.pk,
            duration_seconds=19,
        )
        self.assertIsNotNone(early)
        self.assertFalse(StudentLessonView.objects.exists())
        TutorAssignment.objects.create(tutor=tutor, student=self.learner, subject=lesson.subject, grade=self.grade)
        accepted = ActivityLogger.learner(
            user=self.student,
            learner=self.learner,
            event_type="lesson_opened",
            object_ref=lesson.pk,
            duration_seconds=41,
        )
        project_student_activity(accepted)
        self.assertEqual(StudentLessonView.objects.count(), 1)
        summary = subject_progress(self.learner, lesson.subject)
        self.assertEqual(summary["lessons_completed"], 0)
        self.assertEqual(summary["lessons_total"], 1)
        self.assertEqual(summary["total_time_seconds"], 41)

    def test_postgres_activity_tables_are_private(self):
        if connection.vendor == "postgresql":
            with connection.cursor() as cursor:
                cursor.execute(
                    "SELECT relrowsecurity FROM pg_class WHERE oid = to_regclass(%s)",
                    [StudentAccessEvent._meta.db_table],
                )
                self.assertEqual(cursor.fetchone(), (True,))
