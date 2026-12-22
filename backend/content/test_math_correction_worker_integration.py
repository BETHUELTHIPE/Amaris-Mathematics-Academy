"""Run the trusted correction worker through the same publication gate used by students."""

from datetime import timedelta
from unittest import skipUnless
from unittest.mock import patch
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.core import mail
from django.test import override_settings
from django.urls import reverse
from django.utils import timezone
from rest_framework.test import APITestCase

from . import test_math_correction_quality as quality_fixture
from .math_correction_notification_models import MathCorrectionReadyNotice as Notice
from .math_correction_notifications import drain_correction_ready_notices
from .math_correction_quality import render_available
from .math_correction_tasks import render_verified_correction
from .math_guardian_models import MathTutorGuardianAuthorization as Guardian
from .math_tutor_assets import MathTutorAsset as Asset
from .math_tutor_assets import MathTutorGeneration as Generation
from .models import VideoRequest


@override_settings(
    AMARIS_MATH_TUTOR_ENABLED=True,
    AMARIS_MATH_TUTOR_API_KEY="fixture",
    AMARIS_MATH_TUTOR_SPEECH_MODEL="gpt-realtime-2.1-mini",
    AMARIS_MATH_TUTOR_S3_BUCKET="fixture-private-only",
    AMARIS_MATH_ACTIVITY_ENABLED=True,
    AMARIS_MATH_VERIFIED_CORRECTION_ENABLED=True,
    AMARIS_MATH_CORRECTION_READY_EMAILS_ENABLED=True,
    AMARIS_MATH_CORRECTION_ADMIN_EMAIL="admin@example.test",
    AMARIS_MATH_CLASSROOM_ORIGIN="https://academy.example.test",
    AMARIS_MATH_GUARDIAN_NOMINATION_ENABLED=True,
    AMARIS_MATH_GUARDIAN_REPORTS_ENABLED=True,
    EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend",
)
class CorrectionWorkerIntegrationTests(APITestCase):
    setUp = quality_fixture.CorrectionQualityAPITests.setUp
    make_student = staticmethod(quality_fixture.CorrectionQualityAPITests.make_student)
    sign_in = quality_fixture.CorrectionQualityAPITests.sign_in

    @skipUnless(render_available(), "Install ffmpeg, ffprobe and trusted fonts for the real worker test")
    @patch("content.math_correction_notifications._submit")
    @patch("content.math_correction_tasks.render_verified_correction.apply_async")
    @patch("content.math_tutor_vault.s3")
    @patch("content.math_tutor_realtime.realtime_narration")
    def test_paid_student_owns_verified_ready_video_and_exact_notice_batch(self, speak, storage, queue, dispatch):
        now = timezone.now()
        VideoRequest.objects.create(
            student=self.owner,
            reference="verified-correction-paid-fixture",
            idempotency_key=uuid4().hex,
            programme="caps",
            subject="mathematics",
            level="7",
            topic="synthetic",
            request_type="chapter_topic",
            amount=250,
            status=VideoRequest.Status.QUEUED,
            paid_at=now,
            gateway_verified_at=now,
            ticket_number="verified-correction-fixture",
        )
        Guardian.objects.create(
            student=self.owner,
            email="guardian@example.test",
            correction_notices_allowed=True,
            basis=Guardian.Basis.MINOR,
            evidence_ref=uuid4(),
            reviewed_at=now,
            expires_at=now + timedelta(days=2),
            reviewed_by=get_user_model().objects.create_superuser(
                username="correction-reviewer",
                email="reviewer@example.test",
                password=None,
            ),
        )

        def speech(**args):
            self.assertTrue(args["transcript_validator"](args["text"]))
            self.assertFalse(args["transcript_validator"]("The answer is definitely minus fifty."))
            return quality_fixture.fixture_audio()

        speak.side_effect = speech
        client = storage.return_value
        saved = {}

        def put(**args):
            saved["bytes"] = args["Body"].read()

        def head(**args):
            call = client.put_object.call_args.kwargs
            return {
                "ContentLength": len(saved["bytes"]),
                "ContentType": "video/mp4",
                "ChecksumSHA256": call["ChecksumSHA256"],
                "Metadata": call["Metadata"],
            }

        client.put_object.side_effect = put
        client.head_object.side_effect = head
        with self.captureOnCommitCallbacks(execute=True):
            response = self.client.post(
                reverse("student-math-tutor-generation"),
                {
                    "attempt": self.attempt,
                    "solution_token": self.token,
                    "require_verified_correction": True,
                },
                format="json",
                secure=True,
            )
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.data["mode"], "verified_correction")
        queue.assert_called_once()
        generation = Generation.objects.get(pk=response.data["generation_id"])
        path = reverse("student-math-activities")

        def state():
            return self.client.get(path, secure=True).data["history"][0]["workflow"]

        self.assertEqual(state()["correction_video_status"], "queued")
        self.assertFalse(Notice.objects.exists())
        with self.captureOnCommitCallbacks(execute=True):
            render_verified_correction.apply(args=(str(generation.pk),), throw=True)
            render_verified_correction.apply(args=(str(generation.pk),), throw=True)
        lesson = Asset.objects.get(generation=generation)
        self.assertEqual(lesson.source_id, self.photo.pk)
        self.assertEqual(state()["correction_video_status"], "ready")
        self.assertEqual(state()["correction_video_asset_id"], str(lesson.pk))
        self.assertEqual(bytes(saved["bytes"])[4:8], b"ftyp")
        client.put_object.assert_called_once()
        dispatch.assert_called_once()
        self.assertEqual(set(Notice.objects.values_list("audience", flat=True)), {"student", "guardian", "admin"})
        mail.get_connection()
        mail.outbox.clear()
        self.assertEqual(drain_correction_ready_notices(asset_id=lesson.pk), 3)
        self.assertEqual(drain_correction_ready_notices(asset_id=lesson.pk), 0)
        self.assertEqual(
            {m.to[0] for m in mail.outbox}, {self.owner.email, "guardian@example.test", "admin@example.test"}
        )
        self.sign_in(self.other)
        self.assertEqual(self.client.get(path, secure=True).data["history"], [])
