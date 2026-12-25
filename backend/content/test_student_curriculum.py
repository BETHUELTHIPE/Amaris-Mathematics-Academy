import uuid
from unittest.mock import patch

from django.urls import reverse
from rest_framework.test import APITestCase

from .authentication import SupabaseStudentAuthentication
from .models import StudentRecord
from .testing import REGISTRATION


class CurriculumRegistrationTests(APITestCase):
    def setUp(self):
        self.url = reverse("student-curriculum")
        self.client.credentials(HTTP_AUTHORIZATION="Bearer synthetic-curriculum-token")

    def request_as(self, email, *, metadata=None, data=None, verified=True):
        payload = {
            "id": str(uuid.uuid5(uuid.NAMESPACE_DNS, email)),
            "email": email,
            "email_confirmed_at": "2026-12-01T00:00:00Z" if verified else None,
            "user_metadata": {**REGISTRATION, "curriculum": "", "academic_level": "", **(metadata or {})},
        }
        with patch.object(SupabaseStudentAuthentication, "_validate_token", return_value=payload):
            if data is None:
                return self.client.get(self.url + "?curriculum=ieb&academic_level=Grade+12", secure=True)
            return self.client.post(self.url, data, format="json", secure=True)

    def registered_before(self, email):
        """A student whose record was made before every detail was required."""
        StudentRecord.objects.create(supabase_user_id=uuid.uuid5(uuid.NAMESPACE_DNS, email), email=email)

    def test_three_registration_paths_pin_their_exact_scopes_on_verified_access(self):
        for label, level in (("caps", "Grade 10"), ("ieb", "Grade 10"), ("ncv", "NCV Level 3")):
            email = f"{label}@example.test"
            scope = {"curriculum": label, "academic_level": level}
            response = self.request_as(email, metadata=scope)
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.data, scope)
            self.assertEqual(response["Cache-Control"], "private, no-store")
            self.assertEqual(
                self.request_as(email, metadata={"curriculum": "caps", "academic_level": "Grade 12"}).data, scope
            )
        self.assertEqual(StudentRecord.objects.count(), 3)

    def test_invalid_or_unverified_registration_grants_nothing(self):
        email = "invalid@example.test"
        pair = {"curriculum": "ncv", "academic_level": "Grade 10"}
        self.assertEqual(self.request_as(email, metadata=pair, verified=False).status_code, 401)
        self.assertFalse(StudentRecord.objects.exists())
        self.assertEqual(self.request_as(email, metadata=pair).status_code, 403)
        self.assertFalse(StudentRecord.objects.exists())
        self.registered_before(email)
        self.assertEqual(self.request_as(email, metadata=pair).data, {"curriculum": "", "academic_level": ""})
        self.assertEqual(self.request_as(email, data=pair).status_code, 400)

    def test_legacy_choice_can_be_saved_once_and_cannot_target_another_account(self):
        existing = self.request_as("other@example.test", metadata={"curriculum": "ieb", "academic_level": "Grade 12"})
        other = StudentRecord.objects.get(email="other@example.test")
        email = "legacy@example.test"
        self.registered_before(email)
        self.assertEqual(
            self.request_as(email, metadata={"academic_level": "Grade 9"}).data,
            {"curriculum": "", "academic_level": ""},
        )
        valid = {"curriculum": "ncv", "academic_level": "NCV Level 4"}
        response = self.request_as(email, data={**valid, "userId": str(other.supabase_user_id)})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data, valid)
        self.assertEqual(self.request_as(email, data=valid).status_code, 200)
        self.assertEqual(self.request_as(email, data=existing.data).status_code, 409)
        self.assertEqual(self.request_as("other@example.test").data, existing.data)
