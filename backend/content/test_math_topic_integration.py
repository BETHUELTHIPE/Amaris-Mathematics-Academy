"""Disposable end-to-end backend tests; no live provider or AWS writes."""

import hashlib
import io
import math
import struct
import uuid
import wave
from unittest.mock import patch

from django.test import override_settings
from django.urls import reverse
from django.utils import timezone
from rest_framework.test import APITransactionTestCase

from . import test_math_topic_lesson as fixture
from .math_topic_lesson import AUDIO_RATE, TEACH_SCHEDULE, validate_story
from .math_topic_tasks import render_topic_lesson
from .math_tutor_assets import MathTutorAsset as Asset
from .math_tutor_assets import MathTutorGeneration as Generation
from .models import VideoRequest
from .test_math_tutor import MathTutorTests as StudentFixture


@override_settings(
    AMARIS_MATH_TUTOR_ENABLED=True,
    AMARIS_MATH_TOPIC_LESSONS_ENABLED=True,
    AMARIS_MATH_TUTOR_API_KEY="fixture",
    AMARIS_MATH_TUTOR_S3_BUCKET="fixture-private-only",
)
class TopicIntegrationTests(APITransactionTestCase):
    def setUp(self):
        self.owner = self.make_student("topic-owner")
        self.other = self.make_student("topic-other")
        for student in (self.owner, self.other):
            self.register(student, "caps", "Grade 10")
            now = timezone.now()
            VideoRequest.objects.create(
                student=student,
                reference=uuid.uuid4().hex,
                idempotency_key=uuid.uuid4().hex,
                programme="caps",
                subject="mathematics",
                level="10",
                topic="number-patterns",
                request_type="chapter_topic",
                amount=250,
                status=VideoRequest.Status.QUEUED,
                paid_at=now,
                gateway_verified_at=now,
                ticket_number=uuid.uuid4().hex[:20],
            )
        self.path = reverse("student-math-topic-lessons")
        self.fields = {
            "attempt": str(uuid.uuid4()),
            "grade": 10,
            "subject": "mathematics",
            "language": "en",
            "topic": "number-patterns",
            "lesson_kind": "teach",
        }

    make_student = StudentFixture.make_student
    register = StudentFixture.register
    sign_in = StudentFixture.sign_in

    @patch("content.math_topic_views.reserve_usage")
    @patch("content.math_topic_tasks.render_topic_lesson.apply_async")
    @patch("content.math_topic_views.topic_sources")
    @patch("content.math_tutor_vault.s3")
    @patch("content.math_topic_tasks.generate_story")
    @patch("content.math_topic_render._speak")
    def test_request_render_save_and_owner_range_playback(self, speech, generate, storage, sources, queue, quota):
        curriculum = fixture.curriculum()
        sources.return_value = curriculum, None
        generate.return_value = validate_story(fixture.story(TEACH_SCHEDULE), curriculum, None)

        def synthesize(text, path):
            # Distinguishable synthetic audio, not a real voice quality test.
            frequency = 440 if text.startswith("Step 1.") else 660
            period = b"".join(
                struct.pack("<h", int(700 * math.sin(2 * math.pi * frequency * n / AUDIO_RATE)))
                for n in range(AUDIO_RATE)
            )
            with wave.open(str(path), "wb") as out:
                out.setnchannels(1)
                out.setsampwidth(2)
                out.setframerate(AUDIO_RATE)
                out.writeframes(period * 9)

        speech.side_effect = synthesize
        saved = {}
        client = storage.return_value

        def put(**kwargs):
            saved["bytes"] = kwargs["Body"].read()
            saved["key"] = kwargs["Key"]
            saved["checksum"] = kwargs["ChecksumSHA256"]
            saved["metadata"] = kwargs["Metadata"]

        def head(**kwargs):
            return {
                "ContentLength": len(saved["bytes"]),
                "ContentType": "video/mp4",
                "ChecksumSHA256": saved["checksum"],
                "Metadata": saved["metadata"],
            }

        def get(**kwargs):
            self.assertEqual(kwargs["Key"], saved["key"])
            self.assertEqual(kwargs["Range"], "bytes=0-31")
            return {"Body": io.BytesIO(saved["bytes"][:32]), "ContentLength": 32}

        client.put_object.side_effect = put
        client.head_object.side_effect = head
        client.get_object.side_effect = get
        self.sign_in(self.owner)
        response = self.client.post(self.path, self.fields, format="json", secure=True)
        self.assertEqual(response.status_code, 201, response.data)
        self.assertEqual(response.data["videos_remaining"], 4)
        self.assertIsNone(response.data["duration_seconds"])
        self.assertEqual(response.data["max_duration_seconds"], 900)
        self.assertEqual(response.data["lesson_kind"], "teach")
        self.assertEqual(response.data["grade"], 10)
        self.assertEqual(response.data["stage"], "queued")
        queue.assert_called_once()
        duplicate = self.client.post(self.path, self.fields, format="json", secure=True)
        self.assertEqual(duplicate.status_code, 200)
        self.assertEqual(duplicate.data["generation_id"], response.data["generation_id"])
        self.assertEqual(Generation.objects.count(), 1)
        job = response.data["generation_id"]
        status = reverse("student-math-topic-status", args=[job])
        render_topic_lesson.apply(args=[job], throw=True)
        render_topic_lesson.apply(args=[job], throw=True)
        state = self.client.get(status, secure=True)
        self.assertEqual(state.data["stage"], "ready", state.data)
        self.assertTrue(200 < state.data["duration_seconds"] < 900)
        self.assertEqual(state.data["topic"], "number-patterns")
        row = Generation.objects.get(pk=job)
        self.assertEqual(row.verification_digest, hashlib.sha256(saved["bytes"]).hexdigest())
        self.assertEqual(row.topic_duration_ms, round(state.data["duration_seconds"] * 1000))
        lesson = Asset.objects.get(generation=row)
        self.assertEqual(state.data["asset_id"], str(lesson.pk))
        self.assertEqual(saved["bytes"][4:8], b"ftyp")
        client.put_object.assert_called_once()
        watch = reverse("student-math-vault-watch", args=[lesson.pk])
        video = self.client.get(watch, secure=True, HTTP_RANGE="bytes=0-31")
        self.assertEqual(video.status_code, 206)
        self.assertEqual(video["Content-Length"], "32")
        self.assertEqual(video["Cache-Control"], "private, no-store")
        video.close()
        self.sign_in(self.other)
        self.assertEqual(self.client.get(status, secure=True).status_code, 404)
        self.assertEqual(self.client.get(watch, secure=True, HTTP_RANGE="bytes=0-31").status_code, 404)
        self.assertEqual(client.get_object.call_count, 1)

    @patch("content.math_topic_views.topic_sources")
    def test_disabled_unpaid_and_missing_sources_do_not_allocate(self, sources):
        self.sign_in(self.owner)
        with override_settings(AMARIS_MATH_TOPIC_LESSONS_ENABLED=False):
            self.assertEqual(self.client.post(self.path, self.fields, format="json", secure=True).status_code, 503)
        sources.assert_not_called()
        unpaid = self.make_student("topic-unpaid")
        self.register(unpaid, "caps", "Grade 10")
        self.sign_in(unpaid)
        self.assertEqual(self.client.post(self.path, self.fields, format="json", secure=True).status_code, 403)
        sources.assert_not_called()
        self.sign_in(self.owner)
        from .math_tutor_views import Unavailable

        sources.side_effect = Unavailable("Missing approved examination year.")
        self.assertEqual(self.client.post(self.path, self.fields, format="json", secure=True).status_code, 503)
        self.assertFalse(Generation.objects.exists())

    @patch("content.math_topic_views.archive_context")
    @patch("content.math_topic_views.required_context")
    @patch("content.math_topic_views.s3")
    def test_teach_requests_use_exact_scope_without_requiring_past_papers(self, s3, context, exam_archive):
        from .math_topic_views import topic_sources

        context.return_value = fixture.curriculum()
        selected, history = topic_sources({**self.fields, "curriculum": "caps"})
        self.assertEqual(selected["topic"]["id"], "number-patterns")
        self.assertIsNone(history)
        context.assert_called_once_with(
            s3.return_value, grade=10, subject="mathematics", language="en", topic="number-patterns", curriculum="caps"
        )
        exam_archive.assert_not_called()
        exam_archive.return_value = fixture.load_archive(fixture.archive())
        _, history = topic_sources({**self.fields, "curriculum": "caps", "lesson_kind": "exam_review"})
        self.assertEqual(len(history["years"]), 11)
        exam_archive.assert_called_once()

    @patch("content.math_topic_views.reserve_usage")
    @patch("content.math_topic_tasks.render_topic_lesson.apply_async")
    @patch("content.math_topic_views.topic_sources")
    @patch("content.math_tutor_vault.s3")
    @patch("content.math_topic_tasks.generate_story")
    @patch("content.math_topic_tasks.render_topic")
    def test_video_over_cap_cannot_become_ready_or_enter_s3(self, render, model, storage, sources, queue, reserve):
        sources.return_value = fixture.curriculum(), None
        render.return_value = (None, "a" * 64, 900001)
        self.sign_in(self.owner)
        created = self.client.post(self.path, self.fields, format="json", secure=True)
        self.assertEqual(created.status_code, 201)
        render_topic_lesson.apply(args=[created.data["generation_id"]], throw=True)
        row = Generation.objects.get(pk=created.data["generation_id"])
        self.assertEqual(row.stage, "failed")
        self.assertIsNone(row.topic_duration_ms)
        self.assertFalse(Asset.objects.filter(generation=row).exists())
        storage.return_value.put_object.assert_not_called()
