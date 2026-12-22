from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from django.core import signing
from django.test import TestCase, override_settings
from django.urls import reverse
from rest_framework.exceptions import PermissionDenied
from rest_framework.test import APIRequestFactory, APITestCase, force_authenticate

from .authentication import SupabaseStudentPrincipal
from .math_activity_views import ActivityView
from .math_student_scope import require_matching_scope, student_scope
from .math_topic_views import TopicLessonView
from .math_tutor_assets import MathTutorAsset
from .math_tutor_vault import MathVaultView
from .math_tutor_views import SALT, MathTutorView, read_solution_token
from .models import StudentRecord


def learner(curriculum, academic_level):
    return SimpleNamespace(pk=7, curriculum=curriculum, academic_level=academic_level)


@override_settings(
    AMARIS_MATH_TUTOR_ENABLED=True,
    AMARIS_MATH_TUTOR_API_KEY="test-only",
    AMARIS_MATH_TUTOR_S3_BUCKET="test-only",
    AMARIS_MATH_TOPIC_LESSONS_ENABLED=True,
    AMARIS_MATH_ACTIVITY_ENABLED=True,
)
class MathStudentScopeTests(TestCase):
    def invoke(self, view, student, data):
        request = APIRequestFactory().post("/", data, format="json")
        force_authenticate(request, user=SimpleNamespace(is_authenticated=True, pk=student.pk, student=student))
        return view.as_view()(request)

    def test_only_canonical_scope_pairs_are_known(self):
        for curriculum, label, grade_key in (
            ("caps", "Grade 10", "grade-10"),
            ("ieb", "Grade 10", "grade-10"),
            ("ncv", "NCV Level 3", "ncv-level-3"),
        ):
            self.assertEqual(
                require_matching_scope(learner(curriculum, label), curriculum, grade_key).grade_key, grade_key
            )
        for curriculum, label in (
            ("", "Grade 10"),
            ("ieb", "NCV Level 3"),
            ("ncv", "Grade 10"),
            ("caps", "Grade 13"),
            ("university", "University"),
        ):
            self.assertIsNone(student_scope(learner(curriculum, label)))

    @patch("content.math_tutor_views.paid_access", return_value=True)
    @patch("content.math_tutor_views.required_references")
    @patch("content.math_topic_views.topic_sources")
    @patch("content.math_activity_views.options")
    @patch("content.math_tutor_vault.s3")
    def test_wrong_grade_or_curriculum_rejected_before_sources_or_s3(self, storage, options, sources, references, paid):
        student = learner("caps", "Grade 10")
        response = self.invoke(
            MathTutorView, student, {"grade": "grade-10", "reference_curriculum": "ieb", "topic": "Algebra"}
        )
        self.assertEqual(response.status_code, 403)
        for curriculum, grade in (("caps", 11), ("ieb", 10), ("ncv", 3)):
            with self.subTest(curriculum=curriculum, grade=grade):
                response = self.invoke(
                    TopicLessonView,
                    student,
                    {
                        "attempt": str(uuid4()),
                        "grade": grade,
                        "curriculum": curriculum,
                        "topic": "algebra",
                        "subject": "mathematics",
                    },
                )
                self.assertEqual(response.status_code, 403)
        response = self.invoke(
            ActivityView,
            student,
            {"attempt": str(uuid4()), "track": "ieb-mathematics", "level": "10", "topic": "number-patterns"},
        )
        self.assertEqual(response.status_code, 403)
        response = self.invoke(
            MathVaultView,
            student,
            {"kind": "source", "grade": "grade-11", "topic": "Algebra", "mime": "application/pdf", "size": 200},
        )
        self.assertEqual(response.status_code, 403)
        for provider in (storage, options, sources, references):
            provider.assert_not_called()

    @patch("content.math_tutor_views.paid_access", return_value=False)
    def test_matching_scope_does_not_bypass_payment(self, paid):
        response = self.invoke(
            MathTutorView,
            learner("caps", "Grade 10"),
            {"grade": "grade-10", "reference_curriculum": "caps", "topic": "Algebra"},
        )
        self.assertEqual(response.status_code, 403)
        paid.assert_called_once()

    def test_prior_scope_and_unclassified_solution_tokens_are_rejected(self):
        student = learner("ieb", "Grade 10")
        for payload in ({"curriculum": "caps", "grade": "grade-10"}, {"grade": "grade-10"}):
            with self.assertRaises(PermissionDenied):
                read_solution_token(student, signing.dumps({"student": student.pk, **payload}, salt=SALT))
        valid = signing.dumps({"student": student.pk, "grade": "grade-10", "curriculum": "ieb"}, salt=SALT)
        self.assertEqual(read_solution_token(student, valid)["curriculum"], "ieb")


@override_settings(
    AMARIS_MATH_TUTOR_ENABLED=True,
    AMARIS_MATH_TUTOR_API_KEY="test-only",
    AMARIS_MATH_TUTOR_S3_BUCKET="test-only",
)
class MathStudentVaultScopeTests(APITestCase):
    @patch("content.math_tutor_views.paid_access", return_value=True)
    @patch("content.math_tutor_vault.s3")
    def test_vault_lists_and_serves_only_the_current_scope(self, s3, paid):
        student = StudentRecord.objects.create(
            supabase_user_id=uuid4(),
            email="vault-scope@example.test",
            first_name="Math",
            last_name="Student",
            academic_level="Grade 10",
        )
        # This branch's student-profile curriculum field is provided by the registration stack.
        student.curriculum = "caps"
        self.client.force_authenticate(SupabaseStudentPrincipal(student, str(student.supabase_user_id), student.email))
        records = []
        for curriculum, grade in (("caps", "grade-10"), ("ieb", "grade-10"), ("caps", "grade-11"), ("", "grade-10")):
            records.append(
                MathTutorAsset.objects.create(
                    student=student,
                    curriculum=curriculum,
                    grade=grade,
                    topic="algebra",
                    key=f"synthetic/{uuid4()}",
                    mime="application/pdf",
                    byte_count=9,
                    kind=MathTutorAsset.Kind.SOURCE,
                    status=MathTutorAsset.Status.READY,
                )
            )
        response = self.client.get(reverse("student-math-vault"), secure=True)
        self.assertEqual(response.status_code, 200)
        self.assertEqual([item["id"] for item in response.data["items"]], [str(records[0].pk)])
        for asset in records[1:]:
            url = reverse("student-math-vault-watch", kwargs={"asset_id": asset.pk})
            self.assertEqual(self.client.get(url, secure=True).status_code, 404)
        s3.assert_not_called()
