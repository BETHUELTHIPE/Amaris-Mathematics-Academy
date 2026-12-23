from datetime import datetime, timedelta
from io import StringIO
from unittest.mock import patch
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import TestCase, override_settings

from .math_activity_models import MathTutorActivity
from .math_guardian_models import MathTutorGuardianAuthorization
from .math_tutor_guardians import guardian_recipient
from .models import SiteSettings, StudentRecord


@override_settings(AMARIS_MATH_GUARDIAN_NOMINATION_ENABLED=True, AMARIS_MATH_GUARDIAN_REPORTS_ENABLED=True)
class ClassroomReportIntegration(TestCase):
    def test_reports_only_final_in_window_and_revalidates_approved_guardian(self):
        end = datetime.fromisoformat("2026-12-11T08:00:00+02:00")
        target = StudentRecord.objects.create(supabase_user_id=uuid4(), email="learner@example.test")
        reviewer = get_user_model().objects.create(username="reviewer", is_superuser=True)
        SiteSettings.objects.create(
            site_name="Amaris Academy QA",
            managing_director="QA",
            phone="",
            email="school@example.test",
            address="QA",
            website_url="https://school.example.test",
        )
        for slot, (offset, score) in enumerate(((4, 3), (3, 3), (0.25, 3), (0.125, None), (0, 5)), 1):
            marked = end - timedelta(days=offset)
            MathTutorActivity.objects.create(
                student=target,
                attempt=uuid4(),
                day=marked.date(),
                slot=slot,
                track="caps-mathematics",
                level="7",
                topic="number-patterns",
                started_at=marked - timedelta(minutes=10),
                deadline_at=marked + timedelta(minutes=2),
                marked_at=marked if score is not None else None,
                rubric=[],
                earned_marks=score,
                status="final" if score is not None else "open",
            )
        auth = MathTutorGuardianAuthorization.objects.create(student=target, email="parent@example.test")

        def prepare(kind):
            stop = StringIO()
            with (
                patch.dict(
                    "os.environ",
                    {
                        "AMARIS_MATH_TUTOR_REPORT_ARCHIVE": "1",
                        "AMARIS_MATH_TUTOR_REPORT_BUCKET": "fixture",
                        "AMARIS_MATH_TUTOR_REPORT_REGION": "eu-north-1",
                    },
                ),
                patch("boto3.client"),
                patch("content.management.commands.prepare_math_tutor_reports.store_once", return_value=True) as sink,
            ):
                call_command(
                    "prepare_math_tutor_reports",
                    kind=kind,
                    archive=True,
                    stdout=stop,
                    start=(end - timedelta(days=14 if kind == "progress" else 1)).isoformat(),
                    end=end.isoformat(),
                )
            self.assertIn("outbound_emails=0", stop.getvalue())
            sink.assert_called_once()
            return sink.call_args.args[2]

        with patch("content.math_tutor_guardians.paid_access", return_value=True):
            self.assertIsNone(guardian_recipient(target.pk))
            self.assertIsNone(prepare("progress")["guardian_authorization_id"])
            call_command(
                "review_math_guardian",
                str(auth.pk),
                reviewer_id=reviewer.pk,
                days=30,
                evidence_ref=uuid4(),
                basis=MathTutorGuardianAuthorization.Basis.ADULT,
                verified_authority_and_mailbox=True,
                stdout=StringIO(),
            )
            plan = prepare("progress")
            self.assertEqual(plan["guardian_authorization_id"], str(auth.pk))
            self.assertEqual([mark["awarded"] for mark in plan["marks"]], [3, 3, 3])
            self.assertIn("Amaris Academy QA", plan["official_letterhead_html"])
            self.assertNotIn("parent@example.test", str(plan))
            support = prepare("support")
            self.assertEqual(len(support["support"]), 1)
            self.assertEqual(support["support"][0]["threshold"], 3)
