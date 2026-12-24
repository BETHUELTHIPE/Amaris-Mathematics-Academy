import base64
import io
import json
import uuid
from unittest.mock import Mock, patch

from botocore.exceptions import EndpointConnectionError
from botocore.response import StreamingBody
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import override_settings
from django.urls import reverse
from django.utils import timezone
from PIL import Image
from pypdf import PdfReader, PdfWriter
from rest_framework.exceptions import ValidationError
from rest_framework.test import APITestCase

from content.authentication import SupabaseStudentPrincipal
from content.math_tutor_assets import MathTutorAsset
from content.math_tutor_views import prepare_document
from content.models import Course, CourseCategory, Enrollment, Payment, StudentRecord


def provider_answer(status="solved"):
    data = {
        "status": status,
        "question": "Solve 2x + 3 = 11.",
        "answer": "x is 4.",
        "answer_latex": "x=4",
        "check": "2(4) + 3 = 11.",
        "clarification": "Is the coefficient two?",
        "steps": [
            {
                "title": "Subtract 3",
                "explanation": "Subtract three from both sides.",
                "source_ids": ["fixture"],
                "latex": "2x=8",
                "board": "2x = 8",
                "narration": "Subtract three from both sides. Two x equals eight.",
            },
            {
                "title": "Divide by 2",
                "explanation": "Divide both sides by two.",
                "source_ids": ["fixture"],
                "latex": "x=4",
                "board": "x = 4",
                "narration": "Divide by two. X equals four.",
            },
        ],
    }
    return json.dumps(
        {
            "status": "completed",
            "output": [
                {"type": "message", "content": [{"type": "output_text", "text": json.dumps(data)}]},
            ],
        }
    ).encode()


@override_settings(
    AMARIS_MATH_TUTOR_ENABLED=True,
    AMARIS_MATH_TUTOR_API_KEY="synthetic",
    AMARIS_MATH_TUTOR_SPEECH_MODEL="fixture-speech",
    AMARIS_MATH_TUTOR_S3_BUCKET="fixture-bucket",
)
class MathTutorTests(APITestCase):
    def setUp(self):
        category = CourseCategory.objects.create(name="Maths", slug="maths")
        self.course = Course.objects.create(category=category, title="Maths", slug="maths", price=100)
        self.student = self.make_student("student")
        self.other = self.make_student("other")
        self.solve = reverse("student-math-tutor")
        self.narrate = reverse("student-math-tutor-narration")
        curriculum_patch = patch(
            "content.math_tutor_views.required_context",
            return_value={
                "scope": "caps/grade-12/mathematics/en",
                "academic_year": 2026,
                "topic": {"id": "algebra", "sequence": 1},
                "release_sha256": "a" * 64,
                "references": [{"id": "fixture", "kind": "textbook", "excerpt": "Synthetic reference excerpt."}],
            },
        )
        self.curriculum = curriculum_patch.start()
        self.addCleanup(curriculum_patch.stop)
        s3_patch = patch("content.math_tutor_vault.s3")
        self.s3 = s3_patch.start()
        self.addCleanup(s3_patch.stop)

    @patch("content.math_tutor_views.reserve_usage")
    @patch("content.math_tutor_views.provider", return_value=provider_answer())
    def test_selected_reference_context_and_metadata_are_private(self, provider, _quota):
        from content.math_required_curriculum import CurriculumUnavailable

        self.pay(self.student)
        self.sign_in(self.student)
        body = {"question": "2x+3=11", "grade": "grade-12", "topic": "Algebra"}
        self.assertEqual(self.client.post(self.solve, body, format="json", secure=True).status_code, 400)
        provider.assert_not_called()
        self.curriculum.assert_not_called()
        response = self.client.post(
            self.solve, {**body, "reference_subject": "mathematics"}, format="json", secure=True
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["related_references"][0]["id"], "fixture")
        self.assertNotIn("excerpt", response.data["related_references"][0])
        self.assertIn("Synthetic reference excerpt.", str(provider.call_args.args[1]))
        self.assertFalse(provider.call_args.args[1]["store"])
        provider.reset_mock()
        self.curriculum.side_effect = CurriculumUnavailable()
        self.assertEqual(
            self.client.post(
                self.solve, {**body, "reference_subject": "mathematics"}, format="json", secure=True
            ).status_code,
            503,
        )
        provider.assert_not_called()

    @patch("content.math_tutor_views.reserve_usage")
    @patch("content.math_tutor_views.provider", return_value=provider_answer())
    def test_question_and_answer_are_kept_in_the_students_private_folder(self, _provider, _quota):
        self.pay(self.student)
        self.sign_in(self.student)
        body = {
            "question": "2x+3=11",
            "grade": "grade-12",
            "topic": "Algebra",
            "reference_subject": "mathematics",
        }
        store = self.s3.return_value
        response = self.client.post(self.solve, body, format="json", secure=True)
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.data["saved"])
        self.assertNotIn("model", response.data)
        saved = store.put_object.call_args.kwargs
        self.assertEqual(saved["Bucket"], "fixture-bucket")
        self.assertEqual(saved["ServerSideEncryption"], "AES256")
        folder = f"students/math-tutor/v1/{self.student.supabase_user_id}/grade-12/"
        self.assertTrue(saved["Key"].startswith(folder))
        self.assertTrue(saved["Key"].endswith(".answer.json"))
        record = json.loads(saved["Body"])
        self.assertEqual((record["question"], record["result"]["answer"]), ("2x+3=11", "x is 4."))

        store.put_object.side_effect = EndpointConnectionError(endpoint_url="https://private.example")
        with self.assertLogs("content", "ERROR") as logs:
            response = self.client.post(self.solve, body, format="json", secure=True)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["answer"], "x is 4.")
        self.assertFalse(response.data["saved"])
        self.assertNotIn("2x+3", str(logs.output))

    @patch("content.math_tutor_views.reserve_usage")
    @patch("content.math_tutor_views.provider", return_value=provider_answer())
    def test_ncv_levels_two_to_four_use_their_own_curriculum_and_subject(self, provider, _quota):
        self.pay(self.student)
        self.sign_in(self.student)
        self.register(self.student, "ncv", "NCV Level 3")
        body = {
            "grade": "ncv-level-3",
            "topic": "Complex Numbers",
            "reference_subject": "mathematics",
            "reference_curriculum": "ncv",
            "reference_language": "en",
        }
        response = self.client.post(self.solve, body, format="json", secure=True)
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(self.curriculum.call_args.kwargs["grade"], 3)
        self.assertEqual(self.curriculum.call_args.kwargs["curriculum"], "ncv")
        self.assertEqual(self.curriculum.call_args.kwargs["subject"], "mathematics")
        provider.assert_called_once()
        provider.reset_mock()
        mismatch = {**body, "reference_curriculum": "caps"}
        self.assertEqual(self.client.post(self.solve, mismatch, format="json", secure=True).status_code, 403)
        provider.assert_not_called()

    @patch("content.math_tutor_views.reserve_usage")
    @patch("content.math_tutor_views.provider", return_value=provider_answer())
    def test_grade_and_topic_are_sufficient_and_step_citations_required(self, provider, quota):
        self.pay(self.student)
        self.sign_in(self.student)
        self.register(self.student, "ieb", "Grade 10")
        body = {
            "grade": "grade-10",
            "topic": "Algebra",
            "reference_subject": "mathematics",
            "reference_curriculum": "ieb",
        }
        response = self.client.post(self.solve, body, format="json", secure=True)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.curriculum.call_args.kwargs["grade"], 10)
        self.assertEqual(self.curriculum.call_args.kwargs["curriculum"], "ieb")
        self.assertIn("Teach the exact server-selected topic", str(provider.call_args.args[1]))
        self.assertEqual(response.data["steps"][0]["source_ids"], ["fixture"])
        bad = json.loads(provider_answer())
        answer = json.loads(bad["output"][0]["content"][0]["text"])
        answer["steps"][0]["source_ids"] = ["external-unapproved"]
        bad["output"][0]["content"][0]["text"] = json.dumps(answer)
        provider.return_value = json.dumps(bad).encode()
        self.assertEqual(self.client.post(self.solve, body, format="json", secure=True).status_code, 422)

    @override_settings(AMARIS_MATH_TUTOR_SPEECH_MODEL="gpt-realtime-2.1-mini")
    @patch("content.math_tutor_views.reserve_usage")
    @patch("content.math_tutor_views.provider", return_value=provider_answer())
    @patch("content.math_tutor_realtime.realtime_narration", return_value=b"RIFF-fixture-WAVE")
    def test_owner_only_realtime_wav_uses_the_validated_solution(self, speak, provider, _quota):
        from content.math_tutor_realtime import RealtimeNarrationUnavailable

        self.pay(self.student)
        self.pay(self.other)
        self.sign_in(self.student)
        for student in (self.student, self.other):
            self.register(student, "caps", "Grade 10")
        solve = self.client.post(
            self.solve,
            {
                "grade": "grade-10",
                "topic": "Linear equations",
                "question": "2x+3=11",
                "reference_subject": "mathematics",
            },
            format="json",
            secure=True,
        )
        self.assertEqual(solve.status_code, 200)
        token = solve.data["solution_token"]
        ticket = self.client.post(
            reverse("student-math-tutor-generation"),
            {"attempt": str(uuid.uuid4()), "solution_token": token},
            format="json",
            secure=True,
        )
        self.assertEqual(ticket.status_code, 201)
        data = {"solution_token": token, "generation_id": ticket.data["generation_id"], "step": 2}
        self.sign_in(self.other)
        self.assertEqual(self.client.post(self.narrate, data, format="json", secure=True).status_code, 403)
        speak.assert_not_called()
        self.sign_in(self.student)
        audio = self.client.post(self.narrate, data, format="json", secure=True)
        self.assertEqual(audio.status_code, 200)
        self.assertEqual(audio.headers["Content-Type"], "audio/wav")
        self.assertEqual(audio.headers["Cache-Control"], "private, no-store")
        self.assertEqual(audio.content, b"RIFF-fixture-WAVE")
        self.assertEqual(speak.call_args.kwargs["text"], "Divide by two. X equals four.")
        self.assertEqual(provider.call_count, 1)
        speak.side_effect = RealtimeNarrationUnavailable("fixture-sensitive-error")
        unavailable = self.client.post(self.narrate, data, format="json", secure=True)
        self.assertEqual(unavailable.status_code, 503)
        self.assertNotIn(b"fixture-sensitive-error", unavailable.content)

    def make_student(self, name):
        return StudentRecord.objects.create(
            supabase_user_id=uuid.uuid4(),
            email=f"{name}@example.test",
            first_name=name,
            last_name="Fixture",
            curriculum="caps",
            academic_level="Grade 12",
        )

    def register(self, student, curriculum, academic_level):
        student.curriculum, student.academic_level = curriculum, academic_level
        student.save(update_fields=("curriculum", "academic_level"))

    def sign_in(self, student):
        self.client.force_authenticate(SupabaseStudentPrincipal(student, str(student.supabase_user_id), student.email))

    def pay(self, student, verified=True):
        Enrollment.objects.create(student=student, course=self.course, status=Enrollment.Status.ACTIVE)
        return Payment.objects.create(
            student=student,
            course=self.course,
            reference=f"math-fixture-{student.pk}",
            provider=Payment.Provider.PAYFAST,
            status=Payment.Status.PAID,
            amount=100,
            paid_at=timezone.now(),
            gateway_verified_at=timezone.now() if verified else None,
        )

    def test_signed_out_unpaid_and_unverified_payment_fail_before_provider(self):
        with patch("content.math_tutor_views.provider") as provider:
            self.assertIn(self.client.get(self.solve, secure=True).status_code, (401, 403))
            self.sign_in(self.student)
            self.assertEqual(self.client.get(self.solve, secure=True).status_code, 403)
            self.pay(self.student, False)
            self.assertEqual(
                self.client.post(self.solve, {"question": "2x=8"}, format="multipart", secure=True).status_code, 403
            )
            provider.assert_not_called()

    def test_feature_disabled_even_for_paid_students(self):
        self.pay(self.student)
        self.sign_in(self.student)
        with override_settings(AMARIS_MATH_TUTOR_ENABLED=False):
            self.assertEqual(self.client.get(self.solve, secure=True).status_code, 503)

    @patch("content.math_tutor_views.reserve_usage")
    @patch("content.math_tutor_views.provider", side_effect=[provider_answer(), b"test-narration"])
    def test_solve_photo_then_same_step_audio_with_owner_and_no_store(self, provider, quota):
        self.pay(self.student)
        self.pay(self.other)
        self.sign_in(self.student)
        buf = io.BytesIO()
        Image.new("RGB", (20, 20), "white").save(buf, "PNG")
        saved = MathTutorAsset.objects.create(
            student=self.student,
            kind="source",
            status="ready",
            grade="grade-12",
            curriculum="caps",
            topic="Algebra",
            mime="image/png",
            byte_count=len(buf.getvalue()),
            key="private/test-photo",
        )
        store = Mock()
        store.get_object.return_value = {
            "Body": StreamingBody(io.BytesIO(buf.getvalue()), len(buf.getvalue())),
            "ContentLength": len(buf.getvalue()),
        }
        with patch("content.math_tutor_vault.s3", return_value=store):
            response = self.client.post(
                self.solve,
                {
                    "question": "2x+3=11",
                    "asset": str(saved.pk),
                    "grade": "grade-12",
                    "topic": "Algebra",
                    "reference_subject": "mathematics",
                },
                format="json",
                secure=True,
            )
        store.get_object.assert_called_once_with(Bucket="fixture-bucket", Key="private/test-photo")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers["Cache-Control"], "private, no-store")
        self.assertEqual(response.data["answer_latex"], "x=4")
        self.assertEqual(response.data["check"], "2(4) + 3 = 11.")
        sent = provider.call_args.args[1]
        self.assertFalse(sent["store"])
        self.assertTrue(sent["input"][1]["content"][1]["image_url"].startswith("data:image/jpeg;base64,"))
        self.assertNotIn("signed-work.png", str(sent))
        signed = response.data["solution_token"]
        ticket = self.client.post(
            reverse("student-math-tutor-generation"),
            {"solution_token": signed, "attempt": str(uuid.uuid4())},
            format="json",
            secure=True,
        )
        self.assertEqual(ticket.status_code, 201)
        payload = {"solution_token": signed, "generation_id": ticket.data["generation_id"], "step": 2}
        self.sign_in(self.other)
        self.assertEqual(self.client.post(self.narrate, payload, format="json", secure=True).status_code, 403)
        self.sign_in(self.student)
        bad = {**payload, "solution_token": "forged-token"}
        self.assertEqual(self.client.post(self.narrate, bad, format="json", secure=True).status_code, 403)
        audio = self.client.post(self.narrate, payload, format="json", secure=True)
        self.assertEqual(audio.status_code, 200)
        self.assertEqual(audio.headers["Content-Type"], "audio/mpeg")
        self.assertEqual(audio.headers["Cache-Control"], "private, no-store")
        self.assertEqual(provider.call_args.args[1]["input"], "Divide by two. X equals four.")
        self.assertEqual(quota.call_count, 2)

    @patch("content.math_tutor_views.reserve_usage")
    @patch("content.math_tutor_views.provider", return_value=provider_answer("clarify"))
    def test_unclear_questions_do_not_receive_a_solution_or_video_token(self, provider, quota):
        self.pay(self.student)
        self.sign_in(self.student)
        result = self.client.post(
            self.solve,
            {
                "question": "blurred example",
                "grade": "grade-12",
                "topic": "Algebra",
                "reference_subject": "mathematics",
            },
            format="json",
            secure=True,
        )
        self.assertEqual(result.data, {"status": "clarify", "clarification": "Is the coefficient two?", "saved": True})

    def test_large_pdf_is_sent_to_provider_only_as_selected_pages(self):
        w = PdfWriter()
        for n in range(22):
            w.add_blank_page(width=220 + n, height=440)
        buf = io.BytesIO()
        w.write(buf)
        f = SimpleUploadedFile("student-textbook.pdf", buf.getvalue())
        part, selection = prepare_document(f, 8, 10)
        self.assertEqual(selection, [8, 10, 22])
        trimmed = PdfReader(io.BytesIO(base64.b64decode(part["file_data"].split(",")[1])))
        self.assertEqual([int(page.mediabox.width) for page in trimmed.pages], [227, 228, 229])
        self.assertEqual(part["filename"], "selected-maths-pages.pdf")
        with self.assertRaises(ValidationError):
            prepare_document(SimpleUploadedFile("student-textbook.pdf", buf.getvalue()), 8, 18)

    def test_uploaded_content_is_validated_not_just_the_filename(self):
        with self.assertRaises(ValidationError):
            prepare_document(SimpleUploadedFile("fake.png", b"<html>not an image</html>"))

    def test_a_large_phone_photo_is_reduced_instead_of_refused(self):
        photo = io.BytesIO()
        Image.new("RGB", (8000, 6000), "white").save(photo, "JPEG")
        photo.write(b"\0" * (9 * 1024 * 1024))
        part, pages = prepare_document(SimpleUploadedFile("page.jpg", photo.getvalue()))
        self.assertIsNone(pages)
        with Image.open(io.BytesIO(base64.b64decode(part["image_url"].split(",")[1]))) as sent:
            self.assertEqual(max(sent.size), 2800)

    @patch("content.math_tutor_views.provider")
    def test_quota_failure_never_calls_provider(self, provider):
        self.pay(self.student)
        self.sign_in(self.student)
        with patch("content.math_tutor_views.caches") as caches:
            caches.__getitem__.return_value.add.side_effect = ConnectionError()
            result = self.client.post(
                self.solve,
                {"question": "2x=8", "grade": "grade-12", "topic": "Algebra", "reference_subject": "mathematics"},
                format="json",
                secure=True,
            )
        self.assertEqual(result.status_code, 503)
        provider.assert_not_called()
