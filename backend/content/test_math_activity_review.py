import io
from contextlib import contextmanager
from datetime import datetime, timedelta
from io import StringIO
from unittest.mock import Mock, patch
from uuid import uuid4
from zoneinfo import ZoneInfo

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import Client, override_settings
from django.urls import reverse
from PIL import Image
from rest_framework.test import APITestCase

from .authentication import SupabaseStudentPrincipal
from .math_activity_models import MathTutorActivity
from .math_activity_review import MathActivityReview
from .math_tutor_assets import MathTutorAsset
from .models import StudentRecord
from .test_math_activity import fixture_issue


@override_settings(
    AMARIS_MATH_TUTOR_ENABLED=True,
    AMARIS_MATH_ACTIVITY_ENABLED=True,
    AMARIS_MATH_TUTOR_API_KEY="fixture",
    AMARIS_MATH_TUTOR_SPEECH_MODEL="fixture",
    AMARIS_MATH_TUTOR_S3_BUCKET="fixture",
    AMARIS_MATH_GUARDIAN_REPORTS_ENABLED=False,
    STORAGES={**settings.STORAGES, "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"}},
)
class ClassroomReviewTests(APITestCase):
    def setUp(self):
        students = []
        for name in ("review-owner", "review-peer"):
            students.append(
                StudentRecord.objects.create(
                    supabase_user_id=uuid4(), email=f"{name}@example.test", curriculum="caps", academic_level="Grade 7"
                )
            )
        self.owner, self.peer = students
        self.photo = MathTutorAsset.objects.create(
            student=self.owner,
            kind="source",
            status="ready",
            grade="grade-7",
            curriculum="caps",
            topic="number-patterns",
            byte_count=10,
            mime="image/jpeg",
            key="fictional/private.jpg",
        )
        mark = datetime(2026, 11, 21, 10, tzinfo=ZoneInfo("Africa/Johannesburg"))
        self.activity = MathTutorActivity.objects.create(
            student=self.owner,
            photo=self.photo,
            level="7",
            track="caps-mathematics",
            topic="number-patterns",
            attempt=uuid4(),
            day=mark.date(),
            slot=1,
            status="final",
            earned_marks=3,
            possible_marks=5,
            marked_at=mark,
            started_at=mark - timedelta(minutes=5),
            deadline_at=mark + timedelta(minutes=7),
            rubric=[{"number": 1, "question": "Find the next number.", "answer": 12, "steps": ["Add three."]}],
            readings=[2],
        )
        self.paid = patch("content.math_tutor_views.paid_access", return_value=True)
        self.paid.start()
        self.addCleanup(self.paid.stop)
        # The examination archive is synthetic here; test_math_exam_activity covers its verification.
        for name, replacement in (
            ("content.math_activity_views.s3", {"return_value": Mock()}),
            ("content.math_activity_views.verify_issued", {"return_value": True}),
            ("content.math_activity_views.issue", {"side_effect": fixture_issue}),
            (
                "content.math_activity_views.options",
                {"return_value": {"caps-mathematics": {"7": ["number-patterns", "linear-equations"]}}},
            ),
        ):
            fixture = patch(name, **replacement)
            fixture.start()
            self.addCleanup(fixture.stop)
        self.authenticate(self.owner)
        self.review_endpoint = reverse("student-math-activity-review")

    def authenticate(self, learner):
        self.client.force_authenticate(
            user=(
                None
                if learner is None
                else SupabaseStudentPrincipal(learner, str(learner.supabase_user_id), learner.email)
            )
        )

    def add_review(self, reason="The photographed answer is twelve."):
        return self.client.post(
            self.review_endpoint, {"activity": str(self.activity.pk), "reason": reason}, format="json", secure=True
        )

    def corrections(self):
        return self.client.post(
            reverse("student-math-activity-corrections"),
            {"activity": str(self.activity.pk)},
            format="json",
            secure=True,
        )

    def test_owner_only_idempotent_review_holds_original_mark_and_revokes_new_narration(self):
        token = self.corrections().data["solution_token"]
        self.authenticate(self.peer)
        self.assertEqual(self.add_review().status_code, 404)
        self.authenticate(None)
        self.assertIn(self.add_review().status_code, (401, 403))
        self.authenticate(self.owner)
        first = self.add_review()
        self.assertEqual(first.status_code, 201)
        self.assertEqual(
            (first.data["earned_marks"], first.data["passed"], first.data["review"]["status"]), (3, None, "pending")
        )
        self.assertEqual(first["Cache-Control"], "private, no-store")
        self.assertEqual(self.add_review("A second attempt at a note.").status_code, 200)
        self.assertEqual(MathActivityReview.objects.get().reason, "The photographed answer is twelve.")
        self.activity.refresh_from_db()
        self.assertEqual(self.activity.earned_marks, 3)
        history = self.client.get(reverse("student-math-activities"), secure=True)
        self.assertEqual(history.data["history"][0]["review"]["status"], "pending")
        self.assertEqual(self.corrections().status_code, 400)
        pdf = self.client.get(reverse("student-math-activity-pdf", kwargs={"pk": self.activity.pk}), secure=True)
        self.assertEqual(pdf.status_code, 400)
        gen = self.client.post(
            reverse("student-math-tutor-generation"),
            {"attempt": str(uuid4()), "solution_token": token},
            format="json",
            secure=True,
        )
        self.assertEqual(gen.status_code, 403)

    def report(self):
        out = StringIO()
        call_command(
            "prepare_math_tutor_reports",
            kind="progress",
            start="2026-11-14T08:00:00+02:00",
            end="2026-11-28T08:00:00+02:00",
            stdout=out,
        )
        return out.getvalue()

    def test_pending_and_withdrawn_are_not_reported_superuser_can_dispose_once(self):
        self.assertIn("prepared=1", self.report())
        self.assertEqual(self.add_review().status_code, 201)
        self.assertIn("prepared=0", self.report())
        review = MathActivityReview.objects.get()
        User = get_user_model()
        reader = User.objects.create_user(username="classroom-other-staff", is_staff=True)
        boss = User.objects.create_superuser(username="classroom-review-superuser")
        client = Client()
        page = reverse("admin:content_mathactivityreview_change", args=[review.pk])
        photo = reverse("admin:content_mathactivityreview_photo", kwargs={"review_id": review.pk})
        client.force_login(reader)
        self.assertEqual(client.get(page, secure=True).status_code, 403)
        self.assertEqual(client.get(photo, secure=True).status_code, 403)
        client.force_login(boss)
        response = client.get(page, secure=True)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Questions, answer key and AI readings")
        self.assertContains(response, "Open the original submission privately")
        img = io.BytesIO()
        Image.new("RGB", (120, 120), "white").save(img, "JPEG")

        @contextmanager
        def source(user, id, *, staff_review=False):
            self.assertTrue(staff_review)
            self.assertEqual((user, id), (self.owner, self.photo.pk))
            data = io.BytesIO(img.getvalue())
            data.size = len(img.getvalue())
            yield self.photo, data

        with patch("content.math_activity_review_admin.private_source", side_effect=source):
            preview = client.get(photo, secure=True)
        self.assertEqual(preview.status_code, 200)
        self.assertEqual(preview["Content-Type"], "image/jpeg")
        self.assertIn("no-store", preview["Cache-Control"])
        decision = client.post(
            page,
            {"status": "voided", "staff_note": "The final answer was misread. Try a fresh activity.", "_save": "Save"},
            secure=True,
        )
        self.assertEqual(decision.status_code, 302)
        review.refresh_from_db()
        self.assertEqual((review.status, review.reviewed_by_id), ("voided", boss.pk))
        self.assertIsNotNone(review.reviewed_at)
        self.assertEqual(self.add_review().data["review"]["staff_note"], review.staff_note)
        self.assertEqual(
            client.post(page, {"status": "confirmed", "staff_note": "Do not overwrite."}, secure=True).status_code, 403
        )
        self.assertIn("prepared=0", self.report())
        self.activity.refresh_from_db()
        self.assertEqual(self.activity.earned_marks, 3)
        with patch("content.math_activity_views._store_activity"):
            retry = self.client.post(
                reverse("student-math-activities"),
                {"attempt": str(uuid4()), "track": "caps-mathematics", "level": "7", "topic": "linear-equations"},
                format="json",
                secure=True,
            )
        self.assertEqual(retry.status_code, 201, "A withdrawn mark must not force same-topic remediation")

    def test_confirmed_mark_returns_to_report_without_changing_original(self):
        self.assertEqual(self.add_review().status_code, 201)
        review = MathActivityReview.objects.get()
        boss = get_user_model().objects.create_superuser(username="confirm-review-superuser")
        client = Client()
        client.force_login(boss)
        page = reverse("admin:content_mathactivityreview_change", args=[review.pk])
        response = client.post(
            page,
            {"status": "confirmed", "staff_note": "Checked the written answer and the key.", "_save": "Save"},
            secure=True,
        )
        self.assertEqual(response.status_code, 302)
        self.assertIn("prepared=1", self.report())
        self.assertEqual(self.corrections().status_code, 200)
        self.activity.refresh_from_db()
        self.assertEqual(self.activity.earned_marks, 3)
