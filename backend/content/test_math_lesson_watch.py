from datetime import timedelta
from unittest.mock import patch
from uuid import uuid4

from django.core import mail
from django.test import override_settings
from django.urls import reverse
from django.utils import timezone
from rest_framework.test import APITestCase

from .authentication import SupabaseStudentPrincipal
from .math_activity_models import MathTutorActivity
from .math_lesson_watch import fingerprint
from .math_lesson_watch_models import MathLessonWatch as Watch
from .math_lesson_watch_notices import send_watch_notices
from .math_tutor_assets import MathTutorAsset, MathTutorGeneration
from .models import StudentRecord


@override_settings(
    AMARIS_MATH_TUTOR_ENABLED=True,
    AMARIS_MATH_TUTOR_API_KEY="fixture-only",
    AMARIS_MATH_CLASSROOM_WATCH_ENABLED=True,
    AMARIS_MATH_CLASSROOM_WATCH_EMAILS_ENABLED=True,
    AMARIS_MATH_CLASSROOM_ORIGIN="https://academy.example.test",
    EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend",
)
class LessonWatchTests(APITestCase):
    def setUp(self):
        self.now = timezone.now()
        self.student = self.owner()
        self.asset = self.lesson(self.student)
        self.url = reverse("student-math-lesson-progress", args=[self.asset.pk])
        self.use(self.student)

    @staticmethod
    def owner():
        identity = uuid4()
        return StudentRecord.objects.create(
            supabase_user_id=identity, email=f"{identity}@example.test", curriculum="caps", academic_level="Grade 7"
        )

    def use(self, student, auth=None):
        self.client.force_authenticate(
            SupabaseStudentPrincipal(student, str(student.supabase_user_id), student.email), token=auth
        )

    def lesson(self, student):
        row = MathTutorActivity.objects.create(
            student=student,
            attempt=uuid4(),
            day=self.now.date(),
            slot=1,
            track="caps-mathematics",
            level="7",
            topic="number-patterns",
            started_at=self.now - timedelta(minutes=2),
            deadline_at=self.now + timedelta(minutes=10),
            marked_at=self.now,
            status="final",
            rubric=[],
            earned_marks=3,
            possible_marks=5,
        )
        generation = MathTutorGeneration.objects.create(
            student=student,
            attempt=uuid4(),
            activity=row,
            day=self.now.date(),
            slot=1,
            solution_hash="a" * 64,
            expires_at=self.now + timedelta(hours=1),
        )
        return MathTutorAsset.objects.create(
            student=student,
            generation=generation,
            kind="lesson",
            status="ready",
            grade="grade-7",
            curriculum="caps",
            topic="Test correction",
            key=f"private/{uuid4()}",
            mime="video/webm",
            byte_count=42,
        )

    def ping(self, elapsed, start, end, ended=False, duration=12000):
        with patch("content.math_lesson_watch.timezone.now", return_value=self.now + timedelta(seconds=elapsed)):
            return self.client.post(
                self.url,
                {"start_ms": start, "end_ms": end, "ended": ended, "duration_ms": duration},
                format="json",
                secure=True,
            )

    @patch("content.math_tutor_views.paid_access", return_value=True)
    def test_opening_and_seeking_cannot_complete_and_resume_and_end_can(self, _):
        self.assertEqual(self.client.get(self.url, secure=True).data, {"prefix_ms": 0, "finished": False})
        self.assertFalse(Watch.objects.exists())
        self.assertEqual(self.ping(0, 10500, 12000, True).data["prefix_ms"], 0)
        self.assertEqual(self.ping(1, 0, 2500).data["prefix_ms"], 2500)
        self.assertEqual(self.ping(5, 10500, 12000, True).data, {"prefix_ms": 2500, "finished": False})
        self.assertEqual(self.ping(6, 2300, 7500).data["prefix_ms"], 7500)
        full = self.ping(10, 7300, 12000, True)
        self.assertEqual(full.data, {"prefix_ms": 12000, "finished": True})
        self.assertIn("no-store", full["Cache-Control"])
        ended_at = Watch.objects.get().finished_at
        self.ping(25, 8000, 12000, True)
        self.assertEqual(Watch.objects.get().finished_at, ended_at)
        self.assertEqual(Watch.objects.count(), 1)

    @patch("content.math_tutor_views.paid_access", return_value=True)
    def test_other_student_disabled_and_acceptance_email_not_recorded(self, _):
        self.use(self.owner())
        self.assertEqual(self.client.get(self.url, secure=True).status_code, 404)
        self.assertEqual(self.ping(0, 0, 2200).status_code, 404)
        self.use(self.student, {"provider": "github-actions-oidc"})
        self.assertEqual(self.ping(0, 0, 2200).status_code, 200)
        self.assertEqual(Watch.objects.get().email_fingerprint, "")
        with override_settings(AMARIS_MATH_CLASSROOM_WATCH_ENABLED=False):
            self.assertEqual(self.client.get(self.url, secure=True).status_code, 404)

    @patch("content.math_lesson_watch_notices.paid_access", return_value=True)
    def test_letters_are_once_only_and_not_for_just_opening_or_recent_playback(self, _):
        completed = Watch.objects.create(
            asset=self.asset,
            email_fingerprint=fingerprint(self.student),
            prefix_ms=12000,
            started_at=self.now - timedelta(minutes=1),
            last_advance_at=self.now,
            finished_at=self.now,
        )
        other = self.owner()
        reminder = self.lesson(other)
        Watch.objects.create(
            asset=reminder,
            email_fingerprint=fingerprint(other),
            prefix_ms=6500,
            started_at=self.now - timedelta(hours=51),
            last_advance_at=self.now - timedelta(hours=50),
        )
        recent = self.owner()
        Watch.objects.create(
            asset=self.lesson(recent),
            email_fingerprint=fingerprint(recent),
            prefix_ms=6500,
            started_at=self.now - timedelta(hours=1),
            last_advance_at=self.now - timedelta(hours=1),
        )
        self.lesson(self.owner())  # Generated but never opened or played.
        with override_settings(AMARIS_MATH_CLASSROOM_WATCH_EMAILS_ENABLED=False):
            self.assertEqual(send_watch_notices(now=self.now), 0)
        self.assertEqual(send_watch_notices(now=self.now), 2)
        self.assertEqual(send_watch_notices(now=self.now), 0)
        by_address = {m.to[0]: m for m in mail.outbox}
        self.assertEqual(set(by_address), {self.student.email, other.email})
        self.assertIn("Well done", by_address[self.student.email].subject)
        self.assertIn("ready to finish", by_address[other.email].subject)
        for message in mail.outbox:
            self.assertIn("https://academy.example.test/dashboard/ai-math-tutor", message.body)
            self.assertNotIn("Test correction", message.body)
            self.assertIn("Amaris", message.alternatives[0].content)
        completed.refresh_from_db()
        self.assertIsNotNone(completed.congrats_sent_at)

    @patch("content.math_lesson_watch_notices.paid_access", return_value=True)
    def test_stale_email_address_is_not_contacted(self, _):
        Watch.objects.create(
            asset=self.asset,
            email_fingerprint=fingerprint(self.student),
            prefix_ms=12000,
            started_at=self.now - timedelta(minutes=1),
            last_advance_at=self.now,
            finished_at=self.now,
        )
        self.student.email = "changed@example.test"
        self.student.save(update_fields=["email"])
        self.assertEqual(send_watch_notices(now=self.now), 0)
