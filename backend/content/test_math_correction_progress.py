"""Read-only correction progress for the exact learner, activity and verified video."""

from datetime import timedelta
from unittest.mock import patch
from uuid import uuid4

from django.test import override_settings
from django.urls import reverse
from django.utils import timezone
from rest_framework.test import APITestCase

from .authentication import SupabaseStudentPrincipal
from .math_activity_models import MathTutorActivity
from .math_tutor_assets import MathTutorAsset, MathTutorGeneration
from .models import StudentRecord


@override_settings(
    AMARIS_MATH_TUTOR_ENABLED=True,
    AMARIS_MATH_TUTOR_API_KEY="fixture",
    AMARIS_MATH_TUTOR_SPEECH_MODEL="fixture",
    AMARIS_MATH_TUTOR_S3_BUCKET="fixture",
    AMARIS_MATH_ACTIVITY_ENABLED=True,
    AMARIS_MATH_VERIFIED_CORRECTION_ENABLED=True,
)
class CorrectionProgressTests(APITestCase):
    def setUp(self):
        self.owner = StudentRecord.objects.create(
            supabase_user_id=uuid4(), email="owner@example.test", curriculum="caps", academic_level="Grade 7"
        )
        self.other = StudentRecord.objects.create(
            supabase_user_id=uuid4(), email="other@example.test", curriculum="caps", academic_level="Grade 7"
        )
        self.authenticate(self.owner)
        now = timezone.now()
        self.activity = MathTutorActivity.objects.create(
            student=self.owner,
            attempt=uuid4(),
            day=now.date(),
            slot=1,
            track="caps-mathematics",
            level="7",
            topic="number-patterns",
            started_at=now - timedelta(minutes=15),
            deadline_at=now,
            rubric=[],
            status="final",
            marked_at=now,
            earned_marks=2,
        )
        eligibility = patch("content.math_tutor_views.paid_access", return_value=True)
        eligibility.start()
        self.addCleanup(eligibility.stop)

    def authenticate(self, student):
        self.client.force_authenticate(SupabaseStudentPrincipal(student, str(student.supabase_user_id), student.email))

    def workflow(self):
        out = self.client.get(reverse("student-math-activities"), secure=True)
        self.assertEqual(out.status_code, 200)
        return out.data["history"][0]["workflow"]

    def lesson(self, generation, owner):
        return MathTutorAsset.objects.create(
            student=owner,
            generation=generation,
            kind=MathTutorAsset.Kind.LESSON,
            status=MathTutorAsset.Status.READY,
            grade="grade-7",
            curriculum="caps",
            topic=self.activity.topic,
            key=f"qa/opaque/{uuid4()}",
            byte_count=100,
            mime="video/mp4",
        )

    def test_history_discloses_only_matching_verified_asset_at_final_stage(self):
        self.assertEqual(self.workflow()["correction_video_status"], "not_requested")
        now = timezone.now()
        generation = MathTutorGeneration.objects.create(
            student=self.owner,
            activity=self.activity,
            attempt=uuid4(),
            day=self.activity.day,
            slot=1,
            solution_hash="a" * 64,
            expires_at=now + timedelta(minutes=20),
            stage="queued",
        )
        for stage in ("queued", "checking", "rendering", "verifying", "saving", "failed"):
            MathTutorGeneration.objects.filter(pk=generation.pk).update(stage=stage)
            state = self.workflow()
            self.assertEqual(state["correction_video_status"], stage)
            self.assertIsNone(state["correction_video_asset_id"])
        MathTutorGeneration.objects.filter(pk=generation.pk).update(
            stage="ready",
            verified_at=now,
            verification_digest="b" * 64,
        )
        self.assertEqual(self.workflow()["correction_video_status"], "failed")
        lesson = self.lesson(generation, self.other)
        self.assertEqual(self.workflow()["correction_video_status"], "failed")
        self.assertIsNone(self.workflow()["correction_video_asset_id"])
        lesson.student = self.owner
        lesson.save(update_fields=("student",))
        result = self.workflow()
        self.assertEqual(result["correction_video_status"], "ready")
        self.assertEqual(result["correction_video_asset_id"], str(lesson.pk))
        self.assertNotIn(lesson.key, str(result))
        self.assertNotIn("b" * 64, str(result))
        self.authenticate(self.other)
        response = self.client.get(reverse("student-math-activities"), secure=True)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["history"], [])
        self.assertNotIn(str(lesson.pk), str(response.data))
