"""Release integration: actual Django report command and synthetic private S3 wire."""

import json
import os
from datetime import datetime, timedelta
from io import StringIO
from unittest.mock import patch
from uuid import uuid4
from zoneinfo import ZoneInfo

import boto3
from botocore.exceptions import ClientError
from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import TestCase, override_settings

from .math_activity_models import MathTutorActivity
from .math_activity_review import MathActivityReview
from .math_guardian_models import MathTutorGuardianAuthorization
from .math_tutor_guardians import approve_contact, guardian_recipient, revoke_contact, set_contact
from .models import Course, CourseCategory, Enrollment, Payment, SiteSettings, StudentRecord


@override_settings(
    AMARIS_MATH_GUARDIAN_NOMINATION_ENABLED=True,
    AMARIS_MATH_GUARDIAN_REPORTS_ENABLED=True,
)
class ClassroomReportReleaseTests(TestCase):
    def setUp(self):
        self.now = datetime(2026, 12, 29, 8, tzinfo=ZoneInfo("Africa/Johannesburg"))
        time_fixture = patch("django.utils.timezone.now", return_value=self.now)
        time_fixture.start()
        self.addCleanup(time_fixture.stop)
        self.student = StudentRecord.objects.create(supabase_user_id=uuid4(), email="report-learner@example.test")
        self.staff = get_user_model().objects.create(username="fixture-reviewer", is_active=True, is_superuser=True)
        group = CourseCategory.objects.create(name="Fixture", slug="release-fixture")
        course = Course.objects.create(category=group, title="Fixture", slug="release-fixture", price=100)
        Enrollment.objects.create(student=self.student, course=course, status=Enrollment.Status.ACTIVE)
        Payment.objects.create(
            student=self.student,
            course=course,
            status=Payment.Status.PAID,
            provider=Payment.Provider.PAYFAST,
            reference="SYNTHETIC-REPORT-RELEASE",
            amount=100,
            paid_at=self.now,
            gateway_verified_at=self.now,
        )
        SiteSettings.objects.create(
            site_name="Amaris Mathematics Academy",
            email="qa@example.test",
            address="Fixture academy",
            phone="0000000000",
            website_url="https://academy.example.test",
        )
        self.nomination = set_contact(self.student.pk, "report-guardian@example.test")

    def attempt(self, hour, slot, score, level="4"):
        marked_at = self.now - timedelta(days=1, hours=hour)
        return MathTutorActivity.objects.create(
            student=self.student,
            day=marked_at.date(),
            slot=slot,
            attempt=uuid4(),
            track="ncv-mathematics",
            level=level,
            topic="complex-number-products",
            started_at=marked_at - timedelta(minutes=5),
            deadline_at=marked_at + timedelta(minutes=7),
            marked_at=marked_at,
            status="final",
            earned_marks=score,
            possible_marks=5,
            rubric=[],
            readings=[],
        )

    def run_report(self, kind, *, until=None):
        end = until or self.now - timedelta(days=1)
        output = StringIO()
        call_command(
            "prepare_math_tutor_reports",
            kind=kind,
            start=(end - timedelta(days=14 if kind == "progress" else 1)).isoformat(),
            end=end.isoformat(),
            archive=True,
            stdout=output,
        )
        return output.getvalue()

    def test_report_readback_replay_pending_review_and_guardian_revocation(self):
        early = self.attempt(5, 1, 3)
        self.attempt(4, 2, 3)
        latest = self.attempt(2, 3, 3)
        held = self.attempt(1, 4, 5)
        MathActivityReview.objects.create(activity=held, reason="Synthetic held mark")
        self.attempt(3, 5, 5, level="3")  # Another level cannot reset the support streak.
        self.assertIsNone(guardian_recipient(self.student.pk))
        approve_contact(self.nomination.pk, self.staff, MathTutorGuardianAuthorization.Basis.MINOR, uuid4(), 30)
        self.assertEqual(guardian_recipient(self.student.pk).authorization_id, self.nomination.pk)
        archived = {}

        class PrivateStorage:
            def put_object(self, **kw):
                key = kw["Key"]
                self_id = str(self_ref.student.supabase_user_id)
                assert kw["Bucket"] == "amaris-fixture-only"
                assert kw["IfNoneMatch"] == "*" and kw["ServerSideEncryption"] == "AES256"
                assert kw["CacheControl"] == "private, no-store" and "ACL" not in kw
                assert self_id not in key and "@" not in key
                if key in archived:
                    raise ClientError(
                        {"Error": {"Code": "PreconditionFailed"}, "ResponseMetadata": {"HTTPStatusCode": 412}},
                        "PutObject",
                    )
                archived[key] = json.loads(kw["Body"])

        self_ref = self
        with (
            patch.dict(
                os.environ,
                {
                    "AMARIS_MATH_TUTOR_REPORT_ARCHIVE": "1",
                    "AMARIS_MATH_TUTOR_REPORT_BUCKET": "amaris-fixture-only",
                    "AMARIS_MATH_TUTOR_REPORT_REGION": "eu-north-1",
                },
            ),
            patch.object(boto3, "client", return_value=PrivateStorage()),
        ):
            self.assertIn("prepared=1 archived=1 outbound_emails=0", self.run_report("progress"))
            self.assertIn("prepared=1 archived=0 outbound_emails=0", self.run_report("progress"))
            self.assertIn("prepared=1 archived=1 outbound_emails=0", self.run_report("support"))
            revoke_contact(self.student.pk)
            self.assertIsNone(guardian_recipient(self.student.pk))
            self.assertIn("prepared=1 archived=1 outbound_emails=0", self.run_report("progress", until=self.now))
        progress = [r for r in archived.values() if r["kind"] == "progress"]
        self.assertEqual([r["guardian_authorization_id"] for r in progress], [str(self.nomination.pk), None])
        marks = [m["attempt_id"] for m in progress[0]["marks"]]
        self.assertIn(str(early.pk), marks)
        self.assertNotIn(str(held.pk), marks)
        snapshot = next(r for r in archived.values() if r["kind"] == "support")
        self.assertEqual([r["attempt_id"] for r in snapshot["support"]], [str(latest.pk)])
        self.assertIn("optional live Zoom lesson", snapshot["official_letterhead_html"])
        self.assertIn("Amaris Mathematics Academy", snapshot["official_letterhead_html"])
        self.assertNotIn("report-guardian@example.test", json.dumps(archived))
        self.assertNotIn("report-learner@example.test", json.dumps(archived))
