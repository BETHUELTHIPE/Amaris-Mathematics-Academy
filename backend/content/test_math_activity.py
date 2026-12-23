import io
import json
import uuid
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from threading import Barrier
from unittest import skipUnless
from unittest.mock import Mock, patch

from django.contrib.auth import get_user_model
from django.db import connection, connections
from django.test import SimpleTestCase, TransactionTestCase, override_settings
from django.urls import reverse
from PIL import Image
from pypdf import PdfReader
from rest_framework.test import APIClient, APITestCase

from .authentication import SupabaseStudentPrincipal
from .math_activity_bank import grade_items, make_items, passes, topics, tracks
from .math_activity_models import MathTutorActivity
from .math_activity_review import MathActivityReview
from .math_activity_views import Unreadable, _read_photo, _recent_progress
from .math_tutor_assets import MathTutorAsset as Asset
from .math_tutor_assets import MathTutorGeneration
from .models import StudentRecord


def fixture_options():
    return {
        "caps-mathematics": {"7": ["number-patterns"], "9": ["straight-line-gradient"]},
        "caps-mathematical-literacy": {"10": ["unit-prices"]},
        "ncv-mathematics": {"4": ["complex-number-products"]},
        "ncv-mathematical-literacy": {},
    }


def fixture_issue(client, track, level, topic, attempt, excluded=()):
    items = make_items(track, level, topic, attempt)
    for item in items:
        n = item["number"]
        item["provenance"] = {
            "scope": f"test-fixture/{track}/{level}/{topic}",
            "archive_sha256": "a" * 64,
            "year": 2025,
            "sitting": "main",
            "paper_number": 1,
            "question_number": f"{n}.1",
            "pair_id": f"fixture-{attempt}-{n}",
            "paper_id": f"paper-{n}",
            "paper_sha256": "b" * 64,
            "paper_title": "Synthetic test fixture only",
            "memo_id": f"memo-{n}",
            "memo_sha256": "c" * 64,
            "memo_title": "Synthetic test memorandum only",
        }
    return items


@override_settings(
    AMARIS_MATH_TUTOR_ENABLED=True,
    AMARIS_MATH_TUTOR_API_KEY="fixture",
    AMARIS_MATH_TUTOR_SPEECH_MODEL="fixture",
    AMARIS_MATH_TUTOR_S3_BUCKET="fixture",
    AMARIS_MATH_ACTIVITY_ENABLED=True,
)
class ActivityTests(APITestCase):
    def setUp(self):
        self.owner = self.make_student()
        self.other = self.make_student()
        self.authenticate(self.owner)
        self.now = datetime(2026, 12, 11, 20, 0, tzinfo=UTC)
        for name, value in (
            ("content.math_tutor_views.paid_access", True),
            ("django.utils.timezone.now", self.now),
            ("content.math_activity_views.reserve_usage", None),
            ("content.math_activity_views._store_activity", None),
            ("content.math_activity_views.options", fixture_options()),
            ("content.math_activity_views.s3", Mock()),
        ):
            fixture = patch(name, return_value=value)
            mock = fixture.start()
            if name == "django.utils.timezone.now":
                self.clock = mock
            self.addCleanup(fixture.stop)
        for name, function in (
            ("content.math_activity_views.issue", fixture_issue),
            ("content.math_activity_views.verify_issued", lambda *args, **kwargs: True),
        ):
            fixture = patch(name, side_effect=function)
            fixture.start()
            self.addCleanup(fixture.stop)

    @staticmethod
    def make_student():
        ident = uuid.uuid4()
        return StudentRecord.objects.create(
            supabase_user_id=ident, email=f"{ident}@example.test", curriculum="caps", academic_level="Grade 7"
        )

    @staticmethod
    def register(student, curriculum, academic_level):
        student.curriculum, student.academic_level = curriculum, academic_level
        student.save(update_fields=("curriculum", "academic_level"))

    def authenticate(self, student):
        self.client.force_authenticate(SupabaseStudentPrincipal(student, str(student.supabase_user_id), student.email))

    def start(self, attempt=None, **overrides):
        payload = {
            "attempt": str(attempt or uuid.uuid4()),
            "track": "caps-mathematics",
            "level": "7",
            "topic": "number-patterns",
            **overrides,
        }
        return self.client.post(reverse("student-math-activities"), payload, format="json", secure=True)

    def test_workflow_keeps_on_time_original_when_ocr_fails_then_recovers(self):
        self.assertEqual(self.start().status_code, 201)
        row = MathTutorActivity.objects.get()
        writing_path = reverse("student-math-activity-writing")
        submission_path = reverse("student-math-activity-submission")
        self.assertIsNone(
            self.client.get(reverse("student-math-activities"), secure=True).data["history"][0]["workflow"][
                "writing_at"
            ]
        )
        writing = self.client.post(writing_path, {"activity": row.pk}, format="json", secure=True)
        self.assertEqual(writing.status_code, 200)
        self.assertEqual(writing.data["workflow"]["writing_at"], self.now.isoformat())
        photo = self.photo()
        jpeg = io.BytesIO()
        Image.new("RGB", (400, 700), "white").save(jpeg, "JPEG")

        @contextmanager
        def source(student, pk):
            data = io.BytesIO(jpeg.getvalue())
            data.size = len(jpeg.getvalue())
            yield photo, data

        with patch("content.math_activity_views.private_source", side_effect=source):
            owner_submission = self.client.post(
                submission_path,
                {"activity": row.pk, "photo": photo.pk},
                format="json",
                secure=True,
            )
            self.assertEqual(owner_submission.status_code, 200)
            self.assertTrue(owner_submission.data["workflow"]["submitted_on_time"])
            self.assertEqual(owner_submission.data["workflow"]["photo_id"], str(photo.pk))
            self.assertIsNone(owner_submission.data["workflow"]["completed_at"])
            late = self.now + timedelta(minutes=20)
            self.clock.return_value = late
            with patch("content.math_activity_views._read_photo", side_effect=Unreadable):
                self.assertEqual(self.mark(row, photo).status_code, 422)
            no_replace = self.client.post(
                submission_path,
                {"activity": row.pk, "photo": self.photo().pk},
                format="json",
                secure=True,
            )
            self.assertEqual(no_replace.status_code, 400)
            self.authenticate(self.other)
            denied = self.client.post(
                submission_path,
                {"activity": row.pk, "photo": photo.pk},
                format="json",
                secure=True,
            )
            self.assertEqual(denied.status_code, 404)
            self.authenticate(self.owner)
            stored = self.client.get(reverse("student-math-activities"), secure=True).data["history"][0]
            self.assertEqual(stored["status"], "open")
            self.assertEqual(stored["workflow"]["submitted_at"], self.now.isoformat())
            readings = [item["answer"] + 1 for item in row.rubric]
            with (
                patch("content.math_activity_views._read_photo", return_value=readings),
                patch("content.math_activity_views._store_result"),
            ):
                marked = self.mark(row, photo)
            self.assertEqual(marked.status_code, 200)
            self.assertFalse(marked.data["passed"])
            self.assertIsNone(marked.data["workflow"]["completed_at"])

        corrections = self.client.post(
            reverse("student-math-activity-corrections"), {"activity": row.pk}, format="json", secure=True
        )
        self.assertEqual(corrections.status_code, 200)
        self.assertEqual(corrections.data["activity"]["workflow"]["completed_at"], late.isoformat())
        self.assertFalse(corrections.data["activity"]["workflow"]["correction_video_ready"])

        generation = MathTutorGeneration.objects.create(
            student=self.owner,
            day=row.day,
            slot=1,
            attempt=uuid.uuid4(),
            solution_hash="x",
            expires_at=late + timedelta(minutes=25),
            activity=row,
        )
        lesson = Asset.objects.create(
            student=self.owner,
            generation=generation,
            source=photo,
            kind=Asset.Kind.LESSON,
            status=Asset.Status.PENDING,
            grade="grade-7",
            curriculum="caps",
            topic="number-patterns",
            key="isolated-video",
            byte_count=100,
            mime="video/mp4",
        )
        path = reverse("student-math-activities")
        self.assertFalse(self.client.get(path, secure=True).data["history"][0]["workflow"]["correction_video_ready"])
        lesson.status = Asset.Status.READY
        lesson.save(update_fields=("status",))
        self.assertTrue(self.client.get(path, secure=True).data["history"][0]["workflow"]["correction_video_ready"])
        from django.core.management import call_command

        output = io.StringIO()
        call_command("reconcile_math_activity_workflow", end=late.isoformat(), stdout=output)
        health = json.loads(output.getvalue())
        self.assertEqual((health["submitted"], health["ready_videos_current"]), (1, 1))
        self.assertNotIn(str(self.owner.supabase_user_id), output.getvalue())

    def test_workflow_respects_deadline_without_upload(self):
        response = self.start()
        row = MathTutorActivity.objects.get()
        self.assertIsNone(response.data["workflow"]["submitted_at"])
        self.clock.return_value = self.now + timedelta(minutes=13)
        with patch("content.math_activity_views.private_source") as source:
            failure = self.client.post(
                reverse("student-math-activity-submission"),
                {"activity": row.pk, "photo": self.photo().pk},
                format="json",
                secure=True,
            )
        self.assertEqual(failure.status_code, 400)
        source.assert_not_called()
        row.refresh_from_db()
        self.assertIsNone(row.submitted_photo_id)
        self.assertIsNone(row.submitted_at)

    def test_paid_verified_and_valid_level(self):
        self.assertEqual(self.start(topic="not-a-topic").status_code, 400)
        self.assertEqual(
            self.start(track="ncv-mathematics", level="4", topic="complex-number-products").status_code, 403
        )
        with patch("content.math_tutor_views.paid_access", return_value=False):
            self.assertEqual(self.start().status_code, 403)
        with self.settings(AMARIS_MATH_ACTIVITY_ENABLED=False):
            self.assertEqual(self.start().status_code, 503)
        self.client.force_authenticate(None)
        self.assertIn(self.start().status_code, (401, 403))

    def test_grade_specific_options_start_and_preserve_a_signed_grade(self):
        endpoints = reverse("student-math-activities")
        listed = self.client.get(endpoints, secure=True)
        self.assertEqual(listed.data["options"], {"caps-mathematics": {"7": ["number-patterns"]}})
        self.assertEqual(self.start(topic="straight-line-gradient").status_code, 400)
        self.assertEqual(self.start(level="9", topic="straight-line-gradient").status_code, 403)
        self.register(self.owner, "caps", "Grade 9")
        listed = self.client.get(endpoints, secure=True)
        self.assertEqual(listed.data["options"], {"caps-mathematics": {"9": ["straight-line-gradient"]}})
        self.assertEqual(self.start(level="9", topic="straight-line-gradient").status_code, 201)
        row = MathTutorActivity.objects.get()
        jpeg = io.BytesIO()
        Image.new("RGB", (400, 700), "white").save(jpeg, "JPEG")
        answers = [item["answer"] for item in row.rubric]
        self.assertLess(answers[1], 0)
        answers[1] *= -1
        photo = self.photo()

        @contextmanager
        def source(student, pk):
            fake = io.BytesIO(jpeg.getvalue())
            fake.size = len(jpeg.getvalue())
            yield photo, fake

        transcription = json.dumps(
            {
                "answers": [
                    {"number": number, "final": answer, "clear": True} for number, answer in enumerate(answers, start=1)
                ]
            }
        )
        provider_response = json.dumps(
            {
                "status": "completed",
                "output": [
                    {
                        "type": "message",
                        "content": [{"type": "output_text", "text": transcription}],
                    }
                ],
            }
        )
        with (
            patch("content.math_activity_views.private_source", side_effect=source),
            patch("content.math_activity_views.provider", return_value=provider_response),
            patch("content.math_activity_views._store_result"),
        ):
            marked = self.mark(row, photo)
        self.assertEqual(marked.status_code, 200, marked.data)
        self.assertEqual(marked.data["earned_marks"], 4)
        corrections = self.client.post(
            reverse("student-math-activity-corrections"), {"activity": row.pk}, format="json", secure=True
        )
        self.assertEqual(corrections.status_code, 200, corrections.data)
        self.assertEqual([item["number"] for item in corrections.data["mistakes"]], [2])

    def test_ncv_level_four_activity_persists_and_hides_the_answer_key(self):
        endpoint = reverse("student-math-activities")
        topic = "complex-number-products"
        self.register(self.owner, "ncv", "NCV Level 4")
        options = self.client.get(endpoint, secure=True).data["options"]
        self.assertEqual(options, {"ncv-mathematics": {"4": [topic]}})
        self.assertEqual(self.start(track="ncv-mathematics", level="3", topic=topic).status_code, 403)
        attempt = uuid.uuid4()
        params = {"track": "ncv-mathematics", "level": "4", "topic": topic}
        created = self.start(attempt, **params)
        self.assertEqual(created.status_code, 201, created.data)
        self.assertEqual(created.data["topic"], topic)
        self.assertEqual(len(created.data["questions"]), 5)
        self.assertTrue(all(set(item) == {"number", "question", "source"} for item in created.data["questions"]))
        self.assertEqual(self.start(attempt, **params).data["questions"], created.data["questions"])
        self.authenticate(self.other)
        self.assertEqual(self.client.get(endpoint, secure=True).data["history"], [])

    def test_recent_progress_excludes_reviews_preserves_levels_and_never_shares(self):
        endpoint = reverse("student-math-activities")
        self.clock.return_value = datetime(2026, 12, 11, 22, 1, tzinfo=UTC)
        today_sast = datetime(2026, 12, 12).date()

        def grade(*, age, slot=1, mark=3, level="7", student=None, status="final"):
            day = today_sast - timedelta(days=age)
            finished = datetime(day.year, day.month, day.day, tzinfo=UTC) - timedelta(minutes=5)
            return MathTutorActivity.objects.create(
                student=student or self.owner,
                day=day,
                slot=slot,
                attempt=uuid.uuid4(),
                track="caps-mathematics",
                level=level,
                topic="number-patterns",
                status=status,
                earned_marks=mark if status == "final" else None,
                possible_marks=5,
                started_at=finished - timedelta(minutes=4),
                deadline_at=finished + timedelta(minutes=8),
                marked_at=finished if status == "final" else None,
                rubric=[],
                readings=[],
            )

        grade(age=30, mark=5)  # Outside the SAST window.
        grade(age=29, mark=4)  # Exactly 80%, and exactly inside the window.
        original = grade(age=2, mark=3)
        withdrawn = grade(age=1, slot=1, mark=5)
        grade(age=1, slot=2, mark=5, level="8")
        grade(age=1, slot=3, mark=5, student=self.other)
        grade(age=0, status="open")  # Unmarked attempts never enter progress.
        moderator = get_user_model().objects.create(username="progress-reviewer")
        MathActivityReview.objects.create(
            activity=withdrawn,
            reason="Synthetic withdrawn mark",
            status="voided",
            reviewed_at=self.clock.return_value,
            reviewed_by=moderator,
        )
        response = self.client.get(endpoint, secure=True)
        self.assertEqual(response.status_code, 200)
        self.assertIn("no-store", response["Cache-Control"])
        with self.assertNumQueries(1):
            queried = _recent_progress(MathTutorActivity.objects.filter(student=self.owner, level="7"), today_sast)
        self.assertEqual(queried, response.data["progress"])
        self.assertEqual(
            response.data["progress"],
            {
                "days": 30,
                "topics": [
                    {
                        "track": "caps-mathematics",
                        "level": "7",
                        "topic": "number-patterns",
                        "marked": 2,
                        "met_target": 1,
                        "latest_earned": 3,
                        "latest_possible": 5,
                        "latest_met_target": False,
                    },
                ],
            },
        )
        review = MathActivityReview.objects.create(activity=original, reason="Synthetic pending mark")
        pending = self.client.get(endpoint, secure=True).data["progress"]["topics"][0]
        self.assertEqual((pending["marked"], pending["latest_earned"], pending["latest_met_target"]), (1, 4, True))
        review.status, review.reviewed_at, review.reviewed_by = "confirmed", self.clock.return_value, moderator
        review.save(update_fields=("status", "reviewed_at", "reviewed_by"))
        confirmed = self.client.get(endpoint, secure=True).data["progress"]["topics"][0]
        self.assertEqual((confirmed["marked"], confirmed["latest_earned"]), (2, 3))
        self.authenticate(self.other)
        peer = self.client.get(endpoint, secure=True).data["progress"]["topics"]
        self.assertEqual([(x["level"], x["marked"], x["latest_earned"]) for x in peer], [("7", 1, 5)])
        self.client.force_authenticate(None)
        self.assertIn(self.client.get(endpoint, secure=True).status_code, (401, 403))

    def test_attempt_idempotence_and_daily_limit(self):
        attempt = uuid.uuid4()
        first = self.start(attempt)
        self.assertEqual(first.status_code, 201)
        self.assertEqual(set(first.data["questions"][0]), {"number", "question", "source"})
        self.assertEqual(self.start(attempt).data["id"], first.data["id"])
        self.assertEqual(self.start().status_code, 400)
        for step in range(1, 5):
            self.clock.return_value = self.now + timedelta(minutes=13 * step)
            self.assertEqual(self.start().status_code, 201)
        self.clock.return_value = self.now + timedelta(minutes=65)
        denied = self.start()
        self.assertEqual(denied.status_code, 429, denied.data)
        self.assertIn("retry-after", denied)
        self.assertEqual(MathTutorGeneration.objects.count(), 0)
        self.authenticate(self.other)
        self.assertEqual(self.start().status_code, 201)
        self.authenticate(self.owner)
        self.clock.return_value = datetime(2026, 12, 11, 22, 0, tzinfo=UTC)
        self.assertEqual(self.start().status_code, 201)

    def photo(self):
        return Asset.objects.create(
            student=self.owner,
            kind=Asset.Kind.SOURCE,
            status=Asset.Status.READY,
            grade="grade-7",
            curriculum="caps",
            topic="number-patterns",
            key=str(uuid.uuid4()),
            byte_count=100,
            mime="image/jpeg",
        )

    def mark(self, row, photo):
        return self.client.post(
            reverse("student-math-activity-mark"), {"activity": row.pk, "photo": photo.pk}, format="json", secure=True
        )

    def test_photo_to_exact_mark_corrections_and_pdf_private(self):
        self.assertEqual(self.start().status_code, 201)
        row = MathTutorActivity.objects.get()
        photo = self.photo()
        jpeg = io.BytesIO()
        Image.new("RGB", (400, 700), "white").save(jpeg, "JPEG")
        answers = [item["answer"] for item in row.rubric]
        answers[-1] += 1
        objects = {}

        class S3:
            def put_object(self, *, Key, Body, **kwargs):
                self.encrypted = kwargs["ServerSideEncryption"]
                objects[Key] = Body

            def get_object(self, *, Key, **kwargs):
                return {"Body": io.BytesIO(objects[Key])}

        @contextmanager
        def source(student, pk):
            fake = io.BytesIO(jpeg.getvalue())
            fake.size = len(jpeg.getvalue())
            yield photo, fake

        corrections = reverse("student-math-activity-corrections")
        pdf_url = reverse("student-math-activity-pdf", kwargs={"pk": row.pk})
        with (
            patch("content.math_activity_views.private_source", side_effect=source),
            patch("content.math_activity_views._read_photo", return_value=answers) as vision,
            patch("content.math_activity_views.s3", return_value=S3()),
        ):
            self.authenticate(self.other)
            self.assertEqual(self.mark(row, photo).status_code, 404)
            self.assertEqual(self.client.get(pdf_url, secure=True).status_code, 404)
            self.authenticate(self.owner)
            result = self.mark(row, photo)
            self.assertEqual(result.status_code, 200, result.data)
            self.assertEqual(result.data["earned_marks"], 4)
            self.assertTrue(result.data["passed"])
            self.assertEqual(self.mark(row, photo).data["earned_marks"], 4)
            vision.assert_called_once()
            self.assertEqual(self.client.get(pdf_url, secure=True).status_code, 400)
            result = self.client.post(corrections, {"activity": row.pk}, format="json", secure=True)
            self.assertEqual(result.status_code, 200, result.data)
            self.assertEqual([item["number"] for item in result.data["mistakes"]], [5])
            self.assertTrue(result.data["solution_token"])
            pdf = self.client.get(pdf_url, secure=True)
            self.assertEqual(pdf.status_code, 200)
            self.assertEqual(pdf["Cache-Control"], "private, no-store")
            extracted = " ".join(p.extract_text() for p in PdfReader(io.BytesIO(pdf.content)).pages)
            self.assertIn("Amaris Mathematics Academy", extracted)
            self.assertIn("Result: 4/5", extracted)
            self.assertIn("Submitted work", extracted)
            self.assertEqual(len([key for key in objects if key.endswith(".activity.json")]), 1)
            self.authenticate(self.other)
            self.assertEqual(
                self.client.post(corrections, {"activity": row.pk}, format="json", secure=True).status_code, 404
            )
            self.assertEqual(self.client.get(pdf_url, secure=True).status_code, 404)

    def test_below_target_reviews_before_a_fresh_same_topic_retry(self):
        self.assertEqual(self.start().status_code, 201)
        row = MathTutorActivity.objects.get()
        row.earned_marks, row.marked_at, row.status = 3, self.now, MathTutorActivity.Status.FINAL
        row.readings = [item["answer"] + (item["number"] > 3) for item in row.rubric]
        row.save()
        locked = self.start()
        self.assertEqual(locked.status_code, 400)
        self.assertIn("Review the corrections", str(locked.data))
        self.assertEqual(
            self.client.post(
                reverse("student-math-activity-corrections"), {"activity": row.pk}, format="json", secure=True
            ).status_code,
            200,
        )
        self.assertEqual(self.start(topic="linear-equations").status_code, 400)
        next_item = self.start()
        self.assertEqual(next_item.status_code, 201)
        self.assertNotEqual(
            next_item.data["questions"],
            [{"number": item["number"], "question": item["question"]} for item in row.rubric],
        )

    def test_expiry_does_not_create_fail(self):
        self.assertEqual(self.start().status_code, 201)
        row = MathTutorActivity.objects.get()
        self.clock.return_value = self.now + timedelta(minutes=13)
        with patch("content.math_activity_views._read_photo") as vision:
            self.assertEqual(self.mark(row, self.photo()).status_code, 400)
            vision.assert_not_called()
        row.refresh_from_db()
        self.assertIsNone(row.earned_marks)
        self.assertIsNone(row.marked_at)


class ActivityBankTests(SimpleTestCase):
    def test_valid_combinations_generate_five_unique_numbered_items(self):
        for track, levels in tracks().items():
            for level in levels:
                for topic in topics(track, level):
                    first = make_items(track, level, topic, uuid.UUID(int=1))
                    second = make_items(track, level, topic, uuid.UUID(int=2))
                    self.assertNotEqual(first, second)
                    self.assertEqual([question["number"] for question in first], [1, 2, 3, 4, 5])
                    answers = [question["answer"] for question in first]
                    self.assertEqual(grade_items(first, answers), 5)
                    with self.assertRaises(ValueError):
                        grade_items(first, answers[:-1])
                    self.assertTrue(passes(4, 5))
                    self.assertFalse(passes(3, 5))

    @patch("content.math_activity_views.provider")
    def test_unclear_missing_duplicate_and_unconfirmed_symbols_are_not_marks(self, provider):
        expected = [{"number": i} for i in range(1, 6)]
        clean = [{"number": i, "final": i + 10, "clear": True} for i in range(1, 6)]
        for answers in [
            clean,
            clean[:-1],
            [*clean[:-1], dict(clean[0])],
            [*clean[:-1], {"number": 5, "final": None, "clear": False}],
        ]:
            provider.return_value = json.dumps(
                {
                    "status": "completed",
                    "output": [
                        {
                            "type": "message",
                            "content": [{"type": "output_text", "text": json.dumps({"answers": answers})}],
                        }
                    ],
                }
            )
            if answers == clean:
                self.assertEqual(_read_photo(expected, {}), [11, 12, 13, 14, 15])
            else:
                with self.assertRaises(Unreadable):
                    _read_photo(expected, {})


@override_settings(
    AMARIS_MATH_TUTOR_ENABLED=True, AMARIS_MATH_TUTOR_API_KEY="fixture", AMARIS_MATH_ACTIVITY_ENABLED=True
)
@skipUnless(connection.vendor == "postgresql", "Row locks require PostgreSQL")
class ActivityConcurrencyTests(TransactionTestCase):
    def test_parallel_starts_leave_only_one_open_and_use_only_one_slot(self):
        owner = ActivityTests.make_student()
        barrier = Barrier(8)

        def post(_):
            try:
                client = APIClient()
                client.force_authenticate(SupabaseStudentPrincipal(owner, str(owner.supabase_user_id), owner.email))
                barrier.wait(timeout=15)
                return client.post(
                    reverse("student-math-activities"),
                    {
                        "attempt": str(uuid.uuid4()),
                        "track": "caps-mathematics",
                        "level": "7",
                        "topic": "number-patterns",
                    },
                    format="json",
                    secure=True,
                ).status_code
            finally:
                connections.close_all()

        with (
            patch("content.math_tutor_views.paid_access", return_value=True),
            patch("content.math_activity_views._store_activity"),
            patch("content.math_activity_views.options", return_value=fixture_options()),
            patch("content.math_activity_views.issue", side_effect=fixture_issue),
            patch("content.math_activity_views.verify_issued", return_value=True),
            patch("content.math_activity_views.s3", return_value=Mock()),
            ThreadPoolExecutor(max_workers=8) as pool,
        ):
            outcomes = sorted(pool.map(post, range(8)))
        self.assertEqual(outcomes, [201] + [400] * 7)
        self.assertEqual(list(MathTutorActivity.objects.filter(student=owner).values_list("slot", flat=True)), [1])
