"""AWS staging route contracts. Provider validation is mocked; no cloud writes."""

from unittest.mock import patch
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.cache import cache
from django.test import TestCase, override_settings
from django.urls import resolve, reverse
from rest_framework.test import APIClient

from content.authentication import SupabaseStudentAuthentication


@override_settings(
    CACHES={
        "default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"},
        "public": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"},
    }
)
class AWSTutorRouteContractTests(TestCase):
    def setUp(self):
        cache.clear()
        self.client = APIClient()
        self.email = "route-qa@example.test"
        self.user = get_user_model().objects.create_user("route-qa", email=self.email)
        self.user.groups.add(Group.objects.create(name="Tutors"))
        self.payload = {
            "id": str(uuid4()),
            "email": self.email,
            "email_confirmed_at": "2026-10-01T12:00:00Z",
        }

    def test_registered_routes_reject_anonymous_requests_before_lookup(self):
        resource = uuid4()
        cases = (
            ("get", "tutor-dashboard", (), "tutor/dashboard/"),
            ("get", "tutor-earnings", (), "tutor/earnings/"),
            ("post", "tutor-slot-create", (), "tutor/slots/"),
            ("patch", "tutor-slot-update", (987654,), "tutor/slots/987654/"),
            ("get", "tutor-applications", (), "tutor-applications/"),
            ("post", "tutor-applications", (), "tutor-applications/"),
            ("post", "tutor-application-acknowledgement", (), "tutor-applications/acknowledgement/"),
            ("get", "tutor-application-document", (resource,), f"tutor-applications/documents/{resource}/"),
            ("get", "tutor-library", (), "tutor/library/"),
            ("post", "tutor-library", (), "tutor/library/"),
            ("patch", "tutor-library-update", (resource,), f"tutor/library/{resource}/"),
            ("get", "tutor-library-download", (resource,), f"tutor/library/{resource}/download/"),
        )
        for method, name, args, path in cases:
            with self.subTest(method=method, route=name):
                url = reverse(name, args=args)
                self.assertEqual(url, "/api/v1/" + path)
                self.assertEqual(resolve(url).url_name, name)
                response = getattr(self.client, method)(url, secure=True)
                self.assertIn(response.status_code, (401, 403))

    def get_as(self, name, **overrides):
        payload = {**self.payload, **overrides}
        with patch.object(SupabaseStudentAuthentication, "_validate_token", return_value=payload):
            return self.client.get(
                reverse(name), secure=True, HTTP_AUTHORIZATION="Bearer synthetic-route-test"
            )

    def test_approved_tutor_can_read_private_endpoints(self):
        for name in ("tutor-dashboard", "tutor-earnings", "tutor-library", "tutor-applications"):
            with self.subTest(route=name):
                response = self.get_as(name)
                self.assertEqual(response.status_code, 200, name)

    def test_unverified_or_unapproved_identity_cannot_enter_tutor_portal(self):
        for name in ("tutor-dashboard", "tutor-earnings", "tutor-library"):
            with self.subTest(route=name):
                self.assertIn(self.get_as(name, email_confirmed_at=None).status_code, (401, 403))
                self.assertIn(self.get_as(name, email="unapproved@example.test").status_code, (401, 403))
        self.assertIn(self.get_as("tutor-applications", email_confirmed_at=None).status_code, (401, 403))
