import base64
import io
import json
import math
import struct
import uuid
import wave
from datetime import UTC, datetime, timedelta
from unittest import skipUnless
from unittest.mock import Mock, patch

from django.test import SimpleTestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from PIL import Image
from rest_framework.test import APITestCase

from .authentication import SupabaseStudentPrincipal
from .math_activity_bank import make_items
from .math_activity_models import MathTutorActivity as Activity
from .math_activity_review import MathActivityReview
from .math_correction_quality import (
    ArtifactRejected,
    Scene,
    _whiteboard,
    _word_tokens,
    canonical_story,
    lesson_title,
    render_available,
    verify_video,
)
from .math_correction_tasks import render_verified_correction
from .math_tutor_assets import MathTutorAsset as Asset
from .math_tutor_assets import MathTutorGeneration as Generation
from .math_tutor_realtime import RealtimeNarrationUnavailable, realtime_narration
from .models import StudentRecord


def fixture_audio():
    data = io.BytesIO()
    with wave.open(data, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(24000)
        vals = [int(650 * math.sin(2 * math.pi * 400 * i / 24000)) for i in range(24000)]
        wav.writeframes(struct.pack("<" + "h" * len(vals), *vals))
    return data.getvalue()


class NarrationProofTests(SimpleTestCase):
    def test_title_uses_curriculum_label_and_south_african_date(self):
        when = datetime(2026, 12, 11, 22, 58, tzinfo=UTC)
        title = lesson_title("number-patterns", when)
        self.assertEqual(title.topic, "Number patterns")
        self.assertEqual(title.scheduled_local, "12 December 2026  •  00:58 SAST")
        self.assertEqual(lesson_title("algebra", when).topic, "Algebra")

    def test_board_shows_current_step_and_final_only_at_end(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from unittest.mock import patch

        from PIL import ImageDraw

        scene = Scene(1, "Synthetic question", 7, 8, ("First distinct step", "Second distinct step"))
        if not render_available():
            self.skipTest("Renderer fonts unavailable")
        original = ImageDraw.ImageDraw.text
        words = []

        def capture(draw, xy, text, *args, **kwargs):
            words.append(text)
            return original(draw, xy, text, *args, **kwargs)

        with TemporaryDirectory() as tmp, patch.object(ImageDraw.ImageDraw, "text", capture):
            _whiteboard(scene, Path(tmp) / "step.png", step_index=1)
            self.assertIn("Step 1. First distinct step", words)
            self.assertNotIn("Step 2. Second distinct step", words)
            self.assertNotIn("Correct answer: 8", words)
            words.clear()
            _whiteboard(scene, Path(tmp) / "answer.png", step_index=3)
            self.assertIn("Correct answer: 8", words)
            self.assertNotIn("Step 1. First distinct step", words)

    def test_operators_and_numeric_values_must_match(self):
        good = _word_tokens("Four minus eight equals minus four.")
        self.assertEqual(good, _word_tokens("4 − 8 = -4!"))
        self.assertNotEqual(good, _word_tokens("4 − 8 = 4."))
        self.assertNotEqual(_word_tokens("4.5"), _word_tokens("4,5"))
        self.assertNotEqual(_word_tokens("5 ÷ 2"), _word_tokens("5 × 2"))

    def response_audio(self, text=None, item="audio-item"):
        pcm = b"\x01\x02" * 2400
        response = {"id": "response-id"}
        events = [
            {"type": "session.updated"},
            {"type": "response.created", "response": response},
            {
                "type": "response.output_audio.delta",
                "response_id": "response-id",
                "item_id": "audio-item",
                "output_index": 0,
                "content_index": 0,
                "delta": base64.b64encode(pcm).decode(),
            },
        ]
        if text is not None:
            events.append(
                {
                    "type": "response.output_audio_transcript.done",
                    "response_id": "response-id",
                    "item_id": item,
                    "output_index": 0,
                    "content_index": 0,
                    "transcript": text,
                }
            )
        events.append({"type": "response.done", "response": {**response, "status": "completed"}})
        websocket = Mock()
        websocket.recv.side_effect = [json.dumps(e) for e in events]

        def checker(spoken):
            return _word_tokens(spoken) == _word_tokens("minus four")

        with patch("content.math_tutor_realtime.websocket.create_connection", return_value=websocket):
            return realtime_narration(
                key="fixture-only", voice="marin", text="minus four", transcript_validator=checker
            )

    def test_provider_transcript_is_bound_to_the_recorded_audio_part(self):
        self.assertTrue(self.response_audio("−4.").startswith(b"RIFF"))
        for transcript, item in ((None, "audio-item"), ("four", "audio-item"), ("minus four", "wrong-item")):
            with self.assertRaises(RealtimeNarrationUnavailable):
                self.response_audio(transcript, item)


@override_settings(
    AMARIS_MATH_TUTOR_ENABLED=True,
    AMARIS_MATH_TUTOR_API_KEY="fixture",
    AMARIS_MATH_TUTOR_SPEECH_MODEL="gpt-realtime-2.1-mini",
    AMARIS_MATH_TUTOR_S3_BUCKET="fixture-private-only",
    AMARIS_MATH_ACTIVITY_ENABLED=True,
    AMARIS_MATH_VERIFIED_CORRECTION_ENABLED=True,
)
class CorrectionQualityAPITests(APITestCase):
    def setUp(self):
        self.owner, self.other = [self.make_student() for _ in range(2)]
        for name in ("paid_access", "reserve_usage"):
            obj = patch("content.math_tutor_views." + name, return_value=True)
            obj.start()
            self.addCleanup(obj.stop)
        begin = timezone.now() - timedelta(minutes=2)
        self.photo = Asset.objects.create(
            student=self.owner,
            kind=Asset.Kind.SOURCE,
            status=Asset.Status.READY,
            grade="grade-7",
            curriculum="caps",
            topic="number-patterns",
            key="fixture/photo",
            mime="image/png",
            byte_count=2000,
        )
        identity = uuid.uuid4()
        rubric = make_items("caps-mathematics", "7", "number-patterns", identity)
        # Legacy render fixture exercises the rendering pipeline only; the
        # strict S3 pairing implementation has its own byte-level contract tests.
        for item in rubric:
            item["provenance"] = {"pair_id": f"synthetic-{item['number']}"}
        for target in ("content.math_activity_views.verify_issued", "content.math_exam_activity.verify_issued"):
            checker = patch(target, return_value=True)
            checker.start()
            self.addCleanup(checker.stop)
        readings = [r["answer"] for r in rubric]
        readings[1] += 7
        self.activity = Activity.objects.create(
            id=identity,
            student=self.owner,
            photo=self.photo,
            submitted_photo=self.photo,
            attempt=uuid.uuid4(),
            day=begin.date(),
            slot=1,
            track="caps-mathematics",
            level="7",
            topic="number-patterns",
            writing_at=begin,
            submitted_at=begin,
            started_at=begin,
            deadline_at=begin + timedelta(minutes=12),
            marked_at=timezone.now(),
            status=Activity.Status.FINAL,
            rubric=rubric,
            readings=readings,
            earned_marks=4,
            possible_marks=5,
        )
        self.sign_in(self.owner)
        corr = self.client.post(
            reverse("student-math-activity-corrections"), {"activity": self.activity.pk}, format="json", secure=True
        )
        self.assertEqual(corr.status_code, 200)
        self.token = corr.data["solution_token"]
        self.attempt = uuid.uuid4()

    @staticmethod
    def make_student():
        ident = uuid.uuid4()
        return StudentRecord.objects.create(
            supabase_user_id=ident, email=f"{ident}@example.test", curriculum="caps", academic_level="Grade 7"
        )

    def sign_in(self, student):
        self.client.force_authenticate(SupabaseStudentPrincipal(student, str(student.supabase_user_id), student.email))

    def request_generation(self):
        body = {"attempt": self.attempt, "solution_token": self.token, "require_verified_correction": True}
        return self.client.post(reverse("student-math-tutor-generation"), body, format="json", secure=True)

    @patch("content.math_correction_tasks.render_verified_correction.apply_async")
    @patch("content.math_correction_quality.render_available", return_value=True)
    def test_cross_owner_browser_upload_and_duplicate_queue_are_blocked(self, _available, queue):
        self.sign_in(self.other)
        self.assertEqual(self.request_generation().status_code, 403)
        self.sign_in(self.owner)
        with self.captureOnCommitCallbacks(execute=True):
            first = self.request_generation()
            second = self.request_generation()
            self.attempt = uuid.uuid4()
            second_tab = self.request_generation()
        self.assertEqual(first.status_code, 201)
        self.assertEqual(second.status_code, 200)
        self.assertEqual(first.data["mode"], "verified_correction")
        self.assertEqual(first.data["stage"], "queued")
        self.assertEqual(second.data["generation_id"], first.data["generation_id"])
        self.assertEqual(second_tab.data["generation_id"], first.data["generation_id"])
        self.assertEqual(second_tab.data["videos_remaining"], 4)
        queue.assert_called_once()
        result = self.client.post(
            reverse("student-math-vault"),
            {
                "kind": "lesson",
                "grade": "grade-7",
                "topic": "number-patterns",
                "size": 10,
                "mime": "video/mp4",
                "solution_token": self.token,
                "generation_id": first.data["generation_id"],
            },
            format="json",
            secure=True,
        )
        self.assertEqual(result.status_code, 400)
        self.assertFalse(Asset.objects.filter(kind=Asset.Kind.LESSON).exists())

    @patch("content.math_correction_tasks.render_verified_correction.apply_async")
    @patch("content.math_correction_quality.render_available", return_value=False)
    def test_dependency_unavailable_never_spends_daily_slot(self, _available, queue):
        with self.captureOnCommitCallbacks(execute=True):
            result = self.request_generation()
        self.assertEqual(result.status_code, 503)
        queue.assert_not_called()
        self.assertEqual(Generation.objects.count(), 0)

    @override_settings(AMARIS_MATH_VERIFIED_CORRECTION_ENABLED=False)
    def test_required_verification_never_falls_back_or_spends_slot(self):
        self.assertEqual(self.request_generation().status_code, 503)
        self.assertEqual(Generation.objects.count(), 0)

    @patch("content.math_correction_quality.render_available", return_value=True)
    def test_withdrawn_or_changed_mark_cannot_complete(self, _available):
        response = self.request_generation()
        row = Generation.objects.get(pk=response.data["generation_id"])
        MathActivityReview.objects.create(activity=self.activity, reason="Please verify the transcribed answer.")
        render_verified_correction.apply(args=(str(row.pk),), throw=True)
        row.refresh_from_db()
        self.assertEqual(row.stage, Generation.Stage.FAILED)
        self.assertFalse(row.verification_digest)
        self.assertFalse(Asset.objects.filter(generation=row).exists())

    @patch("content.math_correction_quality.render_available", return_value=True)
    @patch("content.math_correction_tasks.render_canonical_video")
    @patch("content.math_correction_tasks.verify_video", side_effect=ArtifactRejected("synthetic corrupt output"))
    def test_corrupt_video_retries_same_slot_then_withholds_publication(self, _verify, render, _available):
        render.return_value = (None, [])
        response = self.request_generation()
        row = Generation.objects.get(pk=response.data["generation_id"])
        render_verified_correction.apply(args=(str(row.pk),), throw=False)
        row.refresh_from_db()
        self.assertEqual(row.stage, Generation.Stage.FAILED)
        self.assertEqual(row.render_attempts, 2)
        self.assertEqual(Generation.objects.count(), 1)
        self.assertFalse(Asset.objects.filter(generation=row).exists())

    @skipUnless(render_available(), "Set up real FFmpeg/ffprobe and fonts to run media acceptance")
    @patch("content.math_tutor_vault.s3")
    @patch("content.math_tutor_realtime.realtime_narration")
    def test_authoritative_render_is_verified_and_saved_once(self, speak, storage):
        def speech_fixture(**args):
            self.assertTrue(args["transcript_validator"](args["text"]))
            self.assertFalse(args["transcript_validator"](args["text"] + " The final answer is minus forty."))
            return fixture_audio()

        speak.side_effect = speech_fixture
        client = storage.return_value
        saved = {}

        def put(**args):
            saved["bytes"] = args["Body"].read()
            return {}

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
        response = self.request_generation()
        row = Generation.objects.get(pk=response.data["generation_id"])

        def prove_media_checks(movie, expected):
            # Check that playable but visually unrelated media is rejected by
            # the real checker, not just when a mock raises a quality error.
            self.assertEqual(expected[0][0].name, "title-card.png")
            self.assertAlmostEqual(expected[0][1], 3, delta=0.25)
            wrong_board = movie.parent / "unrelated.png"
            Image.new("RGB", (1280, 720), "#182030").save(wrong_board)
            with self.assertRaisesRegex(ArtifactRejected, "frame_does_not_match_board"):
                verify_video(movie, [(wrong_board, expected[0][1]), *expected[1:]])
            return verify_video(movie, expected)

        with patch("content.math_correction_tasks.verify_video", side_effect=prove_media_checks):
            render_verified_correction.apply(args=(str(row.pk),), throw=True)
            render_verified_correction.apply(args=(str(row.pk),), throw=True)
        row.refresh_from_db()
        self.assertEqual(row.stage, Generation.Stage.READY)
        self.assertIsNotNone(row.verified_at)
        self.assertEqual(row.render_attempts, 1)
        video = Asset.objects.get(generation=row)
        self.assertEqual(video.source_id, self.photo.pk)
        self.assertEqual(video.student_id, self.owner.pk)
        self.assertEqual(video.status, Asset.Status.READY)
        self.assertNotIn(self.owner.email, video.key)
        self.assertEqual(bytes(saved["bytes"])[4:8], b"ftyp")
        client.put_object.assert_called_once()
        storyboard, digest = canonical_story(Activity.objects.get(pk=self.activity.pk))
        self.assertEqual([scene.number for scene in storyboard], [2])
        self.assertEqual(row.context_digest, digest)
        self.assertIn(
            str(video.pk),
            [item["id"] for item in self.client.get(reverse("student-math-vault"), secure=True).data["items"]],
        )
        MathActivityReview.objects.create(activity=self.activity, reason="Please review the reported final answer.")
        self.assertNotIn(
            str(video.pk),
            [item["id"] for item in self.client.get(reverse("student-math-vault"), secure=True).data["items"]],
        )
        private_player = reverse("student-math-vault-watch", args=[video.pk])
        self.assertEqual(self.client.get(private_player, secure=True).status_code, 404)
        client.get_object.assert_not_called()
