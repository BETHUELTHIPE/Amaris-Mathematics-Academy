from datetime import timedelta
from unittest.mock import patch
from uuid import uuid4

from django.core import mail, signing
from django.core.mail import EmailMultiAlternatives
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from .churn_models import ChurnAssessment, ChurnSnapshot, StudentChurnFollowup
from .models import StudentRecord
from .services.churn_followups import (
    PREFERENCES_SALT,
    deliver_student_churn_followups,
    queue_student_churn_followups,
)
from .tasks import send_student_churn_followup_copies


@override_settings(
    AMARIS_CHURN_REFRESH_KEY="test-only-followup-loopback-key-123456",
    AMARIS_CHURN_FOLLOWUPS_ENABLED=True,
    AMARIS_CHURN_FOLLOWUP_ADMIN_EMAIL="academy@example.test",
    PUBLIC_SITE_URL="https://amaris.example.test",
    EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend",
)
class StudentChurnFollowupTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.student = cls.make_student("Lerato")
        cls.watch = cls.make_student("Tumi")
        cls.inactive = cls.make_student("Mark", is_active=False)

    @staticmethod
    def make_student(name, **fields):
        return StudentRecord.objects.create(
            supabase_user_id=uuid4(), email=f"{name.lower()}@example.test", first_name=name, **fields
        )

    def snapshot(self, now, band=ChurnAssessment.Band.HIGH):
        snapshot = ChurnSnapshot.objects.create(window_start=now, captured_at=now)
        for student, risk in ((self.student, band), (self.watch, ChurnAssessment.Band.WATCH), (self.inactive, band)):
            ChurnAssessment.objects.create(
                snapshot=snapshot, student=student, band=risk, score=80, signals=["inactive", "payment_review"]
            )

    def test_private_airflow_handoff_and_celery_send_matching_letterhead_copies(self):
        self.snapshot(timezone.now())
        url = reverse("airflow-student-churn-followups")
        key = "test-only-followup-loopback-key-123456"
        self.assertEqual(self.client.post(url).status_code, 404)
        self.assertEqual(self.client.post(url, HTTP_X_AMARIS_CHURN_KEY=key, REMOTE_ADDR="192.0.2.7").status_code, 404)
        self.assertEqual(self.client.post(url, HTTP_X_AMARIS_CHURN_KEY=key).json(), {"queued": 1})
        self.assertEqual(self.client.post(url, HTTP_X_AMARIS_CHURN_KEY=key).json(), {"queued": 0})

        self.assertEqual(send_student_churn_followup_copies.run(), 2)
        student_email, admin_email = mail.outbox
        self.assertEqual(student_email.to, [self.student.email])
        self.assertEqual(admin_email.to, ["academy@example.test"])
        self.assertEqual(admin_email.message()["To"], self.student.email)
        self.assertEqual(admin_email.recipients(), ["academy@example.test"])
        self.assertEqual(student_email.reply_to, admin_email.to)
        self.assertEqual(student_email.subject, admin_email.subject)
        self.assertEqual(student_email.body, admin_email.body)
        self.assertEqual(student_email.alternatives, admin_email.alternatives)
        self.assertIn("Hi Lerato", student_email.body)
        self.assertIn("check the status", student_email.body)
        self.assertIn("Amaris Mathematics Academy", student_email.alternatives[0].content)
        self.assertIn('href="https://amaris.example.test/dashboard"', student_email.alternatives[0].content)
        self.assertNotIn("payment_review", student_email.body)
        self.assertEqual(StudentChurnFollowup.objects.get().message, {})

    def test_next_mail_waits_full_two_weeks_even_if_queued_ahead(self):
        now = timezone.now()
        self.snapshot(now)
        self.assertEqual(queue_student_churn_followups(), 1)
        self.assertEqual(deliver_student_churn_followups(), 2)
        sent_at = StudentChurnFollowup.objects.get().student_sent_at
        for offset in (timedelta(hours=6), timedelta(days=13)):
            with patch("django.utils.timezone.now", return_value=sent_at + offset):
                self.snapshot(timezone.now())
                self.assertEqual(queue_student_churn_followups(), 0)
        due = sent_at + timedelta(days=14)
        with patch("django.utils.timezone.now", return_value=due - timedelta(hours=1)):
            self.snapshot(timezone.now())
            self.assertEqual(queue_student_churn_followups(), 1)
            self.assertEqual(deliver_student_churn_followups(), 0)
        with patch("django.utils.timezone.now", return_value=due):
            self.assertEqual(deliver_student_churn_followups(), 2)
            self.assertEqual(queue_student_churn_followups(), 0)
        self.assertEqual(len(mail.outbox), 4)

    def test_failed_admin_copy_retries_only_admin(self):
        self.snapshot(timezone.now())
        queue_student_churn_followups()
        send = EmailMultiAlternatives.send

        def fail_admin(message, *args, **kwargs):
            if message.to == ["academy@example.test"]:
                raise OSError("Synthetic failure")
            return send(message, *args, **kwargs)

        with patch.object(EmailMultiAlternatives, "send", fail_admin):
            self.assertEqual(deliver_student_churn_followups(), 1)
        record = StudentChurnFollowup.objects.get()
        self.assertIsNotNone(record.student_sent_at)
        self.assertIsNone(record.admin_sent_at)
        self.assertEqual(queue_student_churn_followups(), 0)
        self.assertEqual(deliver_student_churn_followups(), 1)
        self.assertEqual(deliver_student_churn_followups(), 0)
        self.assertEqual([item.to for item in mail.outbox], [[self.student.email], ["academy@example.test"]])

    def test_pending_admin_copy_does_not_block_the_next_due_student_check_in(self):
        now = timezone.now()
        self.snapshot(now)
        prior_send = now - timedelta(days=14)
        StudentChurnFollowup.objects.create(student=self.student, deliver_after=prior_send, student_sent_at=prior_send)
        self.assertEqual(queue_student_churn_followups(), 1)
        self.assertEqual(queue_student_churn_followups(), 0)
        self.assertEqual(StudentChurnFollowup.objects.count(), 2)

    def test_stale_and_resolved_risk_do_not_send(self):
        now = timezone.now()
        self.snapshot(now - timedelta(hours=9))
        self.assertEqual(queue_student_churn_followups(), 0)
        self.snapshot(now)
        self.assertEqual(queue_student_churn_followups(), 1)
        with patch("django.utils.timezone.now", return_value=now + timedelta(hours=9)):
            self.assertEqual(deliver_student_churn_followups(), 0)
            self.snapshot(timezone.now(), ChurnAssessment.Band.CLEAR)
            self.assertEqual(deliver_student_churn_followups(), 0)
        self.assertIsNotNone(StudentChurnFollowup.objects.get().closed_at)

    def test_signed_confirmation_stops_queued_and_future_messages(self):
        self.snapshot(timezone.now())
        self.assertEqual(queue_student_churn_followups(), 1)
        token = signing.dumps(str(self.student.supabase_user_id), salt=PREFERENCES_SALT)
        url = reverse("student-churn-email-preferences", args=[token])
        client = Client(enforce_csrf_checks=True)
        self.assertContains(client.get(url, secure=True), "Stop learning check-in emails")
        self.student.refresh_from_db()
        self.assertFalse(self.student.churn_followups_opted_out)
        self.assertEqual(client.post(url, secure=True).status_code, 403)
        response = client.post(
            url, secure=True, HTTP_ORIGIN="https://testserver", HTTP_X_CSRFTOKEN=client.cookies["csrftoken"].value
        )
        self.assertContains(response, "Your preference has been saved")
        self.assertEqual(client.get(url.replace(token, token + "bad"), secure=True).status_code, 404)
        self.assertEqual(deliver_student_churn_followups(), 0)
        self.assertEqual(queue_student_churn_followups(), 0)

    @override_settings(AMARIS_CHURN_FOLLOWUPS_ENABLED=False)
    def test_disabled_automation_does_not_queue_or_deliver(self):
        self.snapshot(timezone.now())
        self.assertEqual(queue_student_churn_followups(), 0)
        self.assertEqual(send_student_churn_followup_copies.run(), 0)
