"""Recruitment notifications use separate authorized recipients and durable retry state."""

from datetime import timedelta
from unittest.mock import patch
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.core import mail
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.test import TestCase, override_settings
from django.utils import timezone

from content.models import TutorApplication
from content.services.tutor_admin_notifications import deliver_admin_notice
from content.services.tutor_applications import deliver_application_acknowledgement
from content.tasks import deliver_tutor_application_admin_notices


@override_settings(
    EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend",
    TUTOR_APPLICATION_ADMIN_EMAILS=["recruitment@example.test"],
    TUTOR_APPLICATION_ADMIN_BASE_URL="https://staging.example.test",
)
class RecruitmentAdministratorNoticeTests(TestCase):
    def setUp(self):
        self.admin = get_user_model().objects.create_superuser(
            "recruitment-test-admin", "recruitment@example.test", "synthetic-unit-test-only"
        )
        self.application = TutorApplication.objects.create(
            supabase_user_id=uuid4(),
            email="applicant@example.test",
            full_name="Synthetic Applicant",
            phone="0123456789",
            location="Pretoria",
            qualification="BSc",
            institution="Example University",
            subjects="Mathematics",
            programmes=["caps"],
            levels="Grade 12",
            teaching_experience="Test",
            availability="Evenings",
            motivation="Synthetic",
        )

    def test_previous_release_can_submit_during_blue_green_overlap(self):
        state = MigrationExecutor(connection).loader.project_state([("content", "0030_tutor_personnel_forms")])
        previous_application = state.apps.get_model("content", "TutorApplication")
        # The previous code omits the recruitment outbox columns from its INSERT.
        application = previous_application.objects.create(
            supabase_user_id=uuid4(),
            email="previous-applicant@example.test",
            full_name="Previous Version",
            phone="0123456789",
            location="Pretoria",
            qualification="BSc",
            institution="Example University",
            subjects="Mathematics",
            programmes=["caps"],
            levels="Grade 12",
            teaching_experience="Test",
            availability="Evenings",
            motivation="Synthetic",
        )
        current = TutorApplication.objects.get(pk=application.pk)
        self.assertEqual(current.admin_notice_attempts, 0)
        self.assertEqual(current.admin_notice_error, "")
        self.assertIsNotNone(current.admin_notice_next_attempt_at)

    def test_separate_applicant_and_admin_mail_and_no_duplicate(self):
        self.assertEqual(deliver_application_acknowledgement(self.application.pk), 1)
        self.assertEqual(deliver_admin_notice(self.application.pk), True)
        self.assertIsNone(deliver_admin_notice(self.application.pk))
        self.assertEqual(len(mail.outbox), 2)
        self.assertEqual(mail.outbox[0].to, [self.application.email])
        self.assertEqual(mail.outbox[1].bcc, [self.admin.email])
        self.assertEqual(mail.outbox[1].to, [])
        self.assertIn(self.application.reference, mail.outbox[1].subject)
        self.assertIn("/admin/content/tutorapplication/", mail.outbox[1].body)
        self.assertIn(self.application.email, mail.outbox[1].body)
        self.assertIn(self.application.qualification, mail.outbox[1].body)
        self.assertNotIn("storage_path", mail.outbox[1].body)
        self.assertEqual(mail.outbox[1].attachments, [])
        self.application.refresh_from_db()
        self.assertIsNotNone(self.application.admin_notice_sent_at)
        self.assertEqual(self.application.admin_notice_attempts, 1)

    def test_failed_admin_mail_does_not_lose_applicant_acknowledgement(self):
        self.assertEqual(deliver_application_acknowledgement(self.application.pk), 1)
        with patch("django.core.mail.EmailMultiAlternatives.send", side_effect=OSError("synthetic failure")):
            self.assertIs(deliver_admin_notice(self.application.pk), False)
        self.application.refresh_from_db()
        self.assertIsNotNone(self.application.acknowledgement_sent_at)
        self.assertIsNone(self.application.admin_notice_sent_at)
        self.assertEqual(self.application.admin_notice_error, "OSError")
        self.assertGreater(self.application.admin_notice_next_attempt_at, timezone.now())
        self.assertIsNone(deliver_admin_notice(self.application.pk))
        TutorApplication.objects.filter(pk=self.application.pk).update(
            admin_notice_next_attempt_at=timezone.now() - timedelta(seconds=1)
        )
        self.assertEqual(deliver_tutor_application_admin_notices.run(), 1)
        self.assertEqual(deliver_tutor_application_admin_notices.run(), 0)
        self.assertEqual(len(mail.outbox), 2)

    def test_unauthorized_recipient_fails_closed(self):
        self.admin.is_staff = False
        self.admin.save(update_fields=["is_staff"])
        self.assertIs(deliver_admin_notice(self.application.pk), False)
        self.assertEqual(len(mail.outbox), 0)

    @override_settings(TUTOR_APPLICATION_ADMIN_EMAILS=["applicant@example.test"])
    def test_applicant_cannot_be_admin_recipient(self):
        self.assertIs(deliver_admin_notice(self.application.pk), False)
        self.assertEqual(len(mail.outbox), 0)

    def test_historical_application_not_requeued(self):
        TutorApplication.objects.filter(pk=self.application.pk).update(admin_notice_next_attempt_at=None)
        self.assertIsNone(deliver_admin_notice())
        self.assertEqual(len(mail.outbox), 0)

    @override_settings(TUTOR_APPLICATION_ADMIN_BASE_URL="http://staging.example.test")
    def test_insecure_review_origin_fails_closed(self):
        self.assertIs(deliver_admin_notice(self.application.pk), False)
        self.assertEqual(len(mail.outbox), 0)
