import uuid
from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.exceptions import PermissionDenied
from django.db import DatabaseError, connection, transaction
from django.test import TestCase, override_settings
from django.utils import timezone

from .activity import STUDENT_EVENTS, TUTOR_EVENTS, UNWIRED_ATTENDANCE_EVENTS, ActivityLogger, record_download
from .billing import issue_invoice
from .models import (
    ActivityEvent,
    GradeLevel,
    Institution,
    LearnerEnrollment,
    SchoolArtifactDownload,
    SectorPricing,
    UploadJob,
)


@override_settings(
    SCHOOLS_ACTIVITY_ENABLED=True,
    SCHOOLS_ACTIVITY_DATA_REGION="",
    SCHOOLS_SYNTHETIC_ACTIVITY_ONLY=True,
    SCHOOLS_DEPLOYMENT_ENV="staging",
)
class SchoolActivityTests(TestCase):
    def setUp(self):
        users = get_user_model()
        now = timezone.now()
        self.office = users.objects.create_user(username="school-office-qa", email="office@example.test")
        self.learner_user = users.objects.create_user(
            username="school-pilot-learner", email="learner@example.test", is_active=False
        )
        self.school = Institution.objects.create(
            name="Synthetic school",
            identifier="123450001",
            sector="CET",
            exam_body="CET",
            province="GP",
            admin_name="Synthetic office",
            admin_email=self.office.email,
            admin_cell="+27000000000",
            approved_at=now,
            exam_body_verified_at=now,
        )
        self.job = UploadJob.objects.create(
            school=self.school,
            uploaded_by=self.office,
            confirmed_by=self.office,
            confirmed_at=now,
            consent_at=now,
            consent_version="test-consent",
            original_filename="synthetic.xlsx",
            status=UploadJob.Status.SUCCEEDED,
            sha256="f" * 64,
        )
        self.learner = LearnerEnrollment.objects.create(
            school=self.school,
            upload=self.job,
            grade=GradeLevel.objects.filter(exam_body="CET").first(),
            first_name="Synthetic",
            last_name="Learner",
            date_of_birth="2014-01-01",
            learner_email=self.learner_user.email,
            account=self.learner_user,
            minor_on_upload=True,
        )
        self.learner.refresh_from_db()

    def test_supported_events_store_opaque_references_only(self):
        tutor = get_user_model().objects.create_user(username="qa-tutor", email="tutor@example.test")
        tutor.groups.add(Group.objects.create(name="Tutors"))
        student_events = {key: kind for key, kind in STUDENT_EVENTS.items() if key not in UNWIRED_ATTENDANCE_EVENTS}
        tutor_events = {key: kind for key, kind in TUTOR_EVENTS.items() if key not in UNWIRED_ATTENDANCE_EVENTS}
        for event, kind in student_events.items():
            self.assertIsNotNone(
                ActivityLogger.learner(
                    user=self.learner_user,
                    learner=self.learner,
                    event_type=event,
                    object_ref=uuid.uuid4() if kind else None,
                )
            )
        for event, kind in tutor_events.items():
            self.assertIsNotNone(
                ActivityLogger.tutor(
                    user=tutor,
                    event_type=event,
                    object_ref=uuid.uuid4() if kind else None,
                    students_affected=1,
                )
            )
        self.assertEqual(ActivityEvent.objects.count(), len(student_events) + len(tutor_events))
        self.assertFalse(ActivityEvent.objects.filter(object_ref__contains="@").exists())

    def test_success_status_opaque_booking_or_role_does_not_prove_attendance(self):
        tutor = get_user_model().objects.create_user(username="qa-tutor", email="tutor@example.test")
        tutor.groups.add(Group.objects.create(name="Tutors"))
        booking_ref = uuid.uuid4()
        self.assertIsNone(
            ActivityLogger.learner(
                user=self.learner_user,
                learner=self.learner,
                event_type="session_attended",
                object_ref=booking_ref,
                result="ATTENDED",
                duration_seconds=300,
            )
        )
        for event_type in ("session_attended", "attendance_marked"):
            with self.subTest(event_type=event_type):
                self.assertIsNone(
                    ActivityLogger.tutor(
                        user=tutor,
                        event_type=event_type,
                        object_ref=booking_ref,
                        students_affected=1,
                        result="ATTENDED",
                    )
                )
        self.assertFalse(ActivityEvent.objects.exists())

    def test_missing_attestation_or_wrong_actor_never_records_child(self):
        self.assertIsNone(ActivityLogger.learner(user=self.office, learner=self.learner, event_type="login"))
        UploadJob.objects.filter(pk=self.job.pk).update(consent_version="")
        self.assertIsNone(ActivityLogger.learner_session(user=self.learner_user, event_type="login"))
        self.assertFalse(ActivityEvent.objects.exists())

    def test_live_identity_and_bad_metrics_are_rejected_in_synthetic_mode(self):
        self.assertIsNone(
            ActivityLogger.learner(
                user=self.learner_user,
                learner=self.learner,
                event_type="video_watched",
                object_ref="real@example.test",
            )
        )
        self.assertIsNone(
            ActivityLogger.learner(
                user=self.learner_user,
                learner=self.learner,
                event_type="exercise_completed",
                object_ref=uuid.uuid4(),
                score="NaN",
            )
        )
        Institution.objects.filter(pk=self.school.pk).update(admin_email="not-a-fixture@example.com")
        self.assertIsNone(ActivityLogger.learner_session(user=self.learner_user, event_type="login"))
        self.assertFalse(ActivityEvent.objects.exists())

    @override_settings(SCHOOLS_SYNTHETIC_ACTIVITY_ONLY=False, SCHOOLS_ACTIVITY_DATA_REGION="eu-north-1")
    def test_stockholm_fails_closed_for_non_synthetic_operation(self):
        self.assertIsNone(ActivityLogger.learner_session(user=self.learner_user, event_type="login"))

    def test_failed_event_write_does_not_abort_outer_transaction(self):
        with patch("school_portal.activity.ActivityEvent.objects.create", side_effect=DatabaseError):
            self.assertIsNone(ActivityLogger.learner_session(user=self.learner_user, event_type="login"))
        self.assertTrue(Institution.objects.filter(pk=self.school.pk).exists())

    def test_download_needs_mfa_and_does_not_store_signed_url(self):
        self.office.is_staff = True
        key = f"school-uploads/schools/{self.school.identifier}/{self.job.pk}/original.xlsx"
        with self.assertRaises(PermissionDenied):
            record_download(user=self.office, kind="UPLOAD", object_ref=self.job.pk, storage_key=key)
        self.office.is_verified = lambda: True
        record_download(user=self.office, kind="UPLOAD", object_ref=self.job.pk, storage_key=key)
        event = SchoolArtifactDownload.objects.get()
        self.assertEqual(event.storage_key, key)
        self.assertEqual(event.actor_id, self.office.pk)
        with self.assertRaises(PermissionDenied):
            record_download(
                user=self.office, kind="UPLOAD", object_ref=self.job.pk, storage_key=key + "?X-Amz-Token=abc"
            )
        with self.assertRaises(PermissionDenied):
            record_download(
                user=self.office,
                kind="REPORT",
                object_ref=self.job.pk,
                storage_key="reports/2026-12-11/students_activity.xlsx",
            )

    @override_settings(SCHOOLS_SECTOR_PRICING_ENABLED=True)
    def test_sector_price_is_configurable_independent_of_exam_body(self):
        self.assertEqual(SectorPricing.objects.count(), 4)
        SectorPricing.objects.filter(sector="CET").update(monthly_per_learner=Decimal("400.00"), months=3)
        invoice = issue_invoice(self.school)
        self.assertEqual(invoice.total, Decimal("1200.00"))
        self.assertEqual(invoice.months, 3)

    def test_postgresql_activity_rows_reject_field_updates(self):
        if connection.vendor != "postgresql":
            self.skipTest("Requires PostgreSQL.")
        row = ActivityLogger.learner_session(user=self.learner_user, event_type="login")
        with self.assertRaises(DatabaseError), transaction.atomic():
            ActivityEvent.objects.filter(pk=row.pk).update(event_type="logout")
        row.refresh_from_db()
        self.assertEqual(row.event_type, "login")

    def test_verified_django_tutor_sessions_log_in_and_out(self):
        tutor = get_user_model().objects.create_user(username="qa-session-tutor", email="tutor@example.test")
        tutor.groups.add(Group.objects.create(name="Tutors"))
        self.client.force_login(tutor)
        self.client.logout()
        self.assertEqual(
            set(ActivityEvent.objects.filter(user=tutor).values_list("event_type", flat=True)), {"login", "logout"}
        )
