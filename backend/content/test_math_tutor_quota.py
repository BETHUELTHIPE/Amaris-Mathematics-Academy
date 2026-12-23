import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from threading import Barrier
from unittest import skipUnless
from unittest.mock import patch

from django.core import signing
from django.db import close_old_connections, connection, connections
from django.test import TransactionTestCase, override_settings
from django.urls import reverse
from rest_framework.exceptions import Throttled
from rest_framework.test import APITestCase

from content.authentication import SupabaseStudentPrincipal
from content.math_tutor_assets import MathTutorGeneration
from content.math_tutor_quota import start_generation
from content.math_tutor_views import SALT
from content.models import StudentRecord


def student():
    ident = uuid.uuid4()
    return StudentRecord.objects.create(
        supabase_user_id=ident,
        email=f"{ident}@example.test",
        first_name="Quota",
        last_name="Fixture",
        curriculum="caps",
        academic_level="Grade 12",
    )


@override_settings(
    AMARIS_MATH_TUTOR_ENABLED=True,
    AMARIS_MATH_TUTOR_API_KEY="fixture",
    AMARIS_MATH_TUTOR_SPEECH_MODEL="fixture",
    AMARIS_MATH_TUTOR_S3_BUCKET="fixture",
)
class MathQuotaTests(APITestCase):
    def setUp(self):
        mock = patch("content.math_tutor_views.paid_access", return_value=True)
        mock.start()
        self.addCleanup(mock.stop)
        self.first = student()
        self.other = student()
        self.path = reverse("student-math-tutor-generation")
        self.signed_tokens = {}

    def reserve(self, owner, attempt=None, token_owner=None):
        self.client.force_authenticate(SupabaseStudentPrincipal(owner, str(owner.supabase_user_id), owner.email))
        signer = (token_owner or owner).pk
        if signer not in self.signed_tokens:
            self.signed_tokens[signer] = signing.dumps(
                {
                    "student": signer,
                    "grade": "grade-12",
                    "curriculum": "caps",
                    "topic": "Algebra",
                    "narration": ["One step"],
                },
                salt=SALT,
            )
        token = self.signed_tokens[signer]
        return self.client.post(
            self.path, {"attempt": str(attempt or uuid.uuid4()), "solution_token": token}, format="json", secure=True
        )

    @patch("content.math_tutor_views.provider")
    def test_five_accepted_and_sixth_denied_before_provider(self, provider):
        for remaining in reversed(range(5)):
            accepted = self.reserve(self.first)
            self.assertEqual(accepted.status_code, 201)
            self.assertEqual(accepted.data["videos_remaining"], remaining)
        denied = self.reserve(self.first)
        self.assertEqual(denied.status_code, 429)
        self.assertIn("midnight South African time", str(denied.data["detail"]))
        self.assertIn("Retry-After", denied)
        self.assertEqual(self.reserve(self.other).status_code, 201)
        self.assertEqual(self.reserve(self.other, token_owner=self.first).status_code, 403)
        provider.assert_not_called()

    @patch("content.math_tutor_quota.timezone.now")
    def test_same_attempt_is_idempotent_and_midnight_sast_resets(self, now):
        now.return_value = datetime(2026, 12, 11, 21, 58, tzinfo=UTC)
        attempt = uuid.uuid4()
        first = self.reserve(self.first, attempt)
        retry = self.reserve(self.first, attempt)
        self.assertEqual(retry.status_code, 200)
        self.assertEqual(retry.data["generation_id"], first.data["generation_id"])
        self.assertEqual(retry.data["videos_remaining"], 4)
        self.assertEqual(first.data["videos_reset_at"], "2026-12-12T00:00:00+02:00")
        for _ in range(4):
            self.assertEqual(self.reserve(self.first).status_code, 201)
        self.assertEqual(self.reserve(self.first).status_code, 429)
        now.return_value = datetime(2026, 12, 11, 22, 0, tzinfo=UTC)
        self.assertEqual(self.reserve(self.first, attempt).status_code, 403)
        result = self.reserve(self.first)
        self.assertEqual(result.status_code, 201)
        self.assertEqual(result.data["videos_remaining"], 4)

    @patch("content.math_tutor_views.provider")
    def test_narration_requires_own_quota_record_and_matching_solution(self, provider):
        token = signing.dumps({"student": self.first.pk, "narration": ["One step"]}, salt=SALT)
        owned, _, _ = start_generation(self.other, uuid.uuid4(), token)
        self.client.force_authenticate(
            SupabaseStudentPrincipal(self.first, str(self.first.supabase_user_id), self.first.email)
        )
        path = reverse("student-math-tutor-narration")
        result = self.client.post(
            path, {"solution_token": token, "generation_id": str(owned.pk), "step": 1}, format="json", secure=True
        )
        self.assertEqual(result.status_code, 403)
        result = self.client.post(path, {"solution_token": token, "step": 1}, format="json", secure=True)
        self.assertEqual(result.status_code, 400)
        provider.assert_not_called()


@skipUnless(connection.vendor == "postgresql", "Row lock concurrency requires PostgreSQL")
class MathQuotaConcurrencyTests(TransactionTestCase):
    def test_eight_simultaneous_requests_cannot_create_more_than_five(self):
        owner = student()
        barrier = Barrier(8)

        def reserve(_):
            close_old_connections()
            try:
                barrier.wait(timeout=15)
                return start_generation(owner, uuid.uuid4(), "synthetic-token")[0].slot
            except Throttled:
                return None
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=8) as executor:
            attempts = list(executor.map(reserve, range(8)))
        self.assertEqual(sorted(slot for slot in attempts if slot is not None), [1, 2, 3, 4, 5])
        self.assertEqual(MathTutorGeneration.objects.filter(student=owner).count(), 5)
