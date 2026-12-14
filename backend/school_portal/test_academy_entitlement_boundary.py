"""Negative integration contract: a paid school seat is not an Academy bearer credential."""

from unittest.mock import Mock

from django.contrib.auth import get_user_model
from django.core.files.storage import InMemoryStorage
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from content.models import Enrollment, LiveClassBooking, StudentRecord

from .billing import issue_invoice, record_payfast
from .models import Institution, SchoolMember
from .test_https_client import SchoolHTTPSClient
from .tests import adult, file_rows
from .uploads import confirm, intake, process


@override_settings(
    SCHOOLS_PORTAL_ENABLED=True,
    SCHOOLS_DEPLOYMENT_ENV="staging",
    SCHOOLS_PORTAL_ORIGIN="https://academy.example.test",
    SCHOOLS_SETUP_LINKS_ENABLED=True,
    SCHOOLS_LEARNER_PAYMENT_GATE=True,
    CACHES={"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}},
)
class SchoolAcademyBoundaryTests(TestCase):
    password = "Synthetic-school-password-87!"
    backend = "school_portal.learner_auth.SchoolLearnerBackend"

    def _covered_learner(self):
        now = timezone.now()
        school = Institution.objects.create(
            name="Synthetic CET",
            identifier="123456780",
            exam_body="CET",
            province="GP",
            address="Test address",
            admin_name="Office",
            admin_email="office@example.test",
            admin_cell="+27712345678",
            approved_at=now,
            exam_body_verified_at=now,
        )
        users = get_user_model().objects
        office = users.create_user(username="test-office", email="office@example.test")
        SchoolMember.objects.create(school=school, user=office, email=office.email, verified_at=now)
        files = InMemoryStorage()
        job = intake(school=school, uploader=office, file=file_rows(adult()), consent=True, storage=files)
        with self.captureOnCommitCallbacks(execute=True):
            confirm(job_id=job.pk, confirmer=office, dispatch=Mock())
        self.assertEqual(process(job.pk, storage=files).status, "SUCCEEDED")
        learner = school.enrollments.get(upload=job)
        learner.account = users.create_user(
            username=f"learner-{learner.pk.hex}",
            email=learner.learner_email,
            password=self.password,
            is_active=False,
        )
        learner.adult_consent_at = now
        learner.adult_consent_version = "school-learner-terms-v1"
        learner.save(update_fields=["account", "adult_consent_at", "adult_consent_version"])
        invoice = issue_invoice(school)
        record_payfast(
            payload={
                "payment_status": "COMPLETE",
                "custom_str1": "amaris-school-v1",
                "amount_gross": f"{invoice.total:.2f}",
                "m_payment_id": str(invoice.pk),
                "pf_payment_id": "synthetic-school-coverage-only",
            },
            verify=Mock(return_value=True),
        )
        return learner

    def test_paid_school_session_does_not_bypass_existing_academy_authorization(self):
        learner = self._covered_learner()
        browser = SchoolHTTPSClient(REMOTE_ADDR="192.0.2.121")
        response = browser.post(
            reverse("school_portal:learner-login"),
            {"username": learner.account.username, "password": self.password},
            secure=True,
        )
        self.assertRedirects(response, reverse("school_portal:learner-home"))
        self.assertEqual(browser.session["_auth_user_backend"], self.backend)
        for route, args in (
            ("student-courses", []),
            ("student-lesson", ["synthetic-course", "synthetic-lesson"]),
            ("student-resume", ["synthetic-course"]),
            ("student-payment-status", ["synthetic-checkout"]),
            ("live-class-booking-status", ["synthetic-booking"]),
        ):
            with self.subTest(route=route):
                result = browser.get(reverse(route, args=args), secure=True)
                self.assertEqual(result.status_code, 401)
                self.assertEqual(result["WWW-Authenticate"], "Bearer")
        for route in ("student-checkout", "live-class-checkout"):
            with self.subTest(route=route):
                self.assertEqual(
                    browser.post(reverse(route), {}, content_type="application/json", secure=True).status_code,
                    401,
                )
        self.assertFalse(StudentRecord.objects.exists())
        self.assertFalse(Enrollment.objects.exists())
        self.assertFalse(LiveClassBooking.objects.exists())
