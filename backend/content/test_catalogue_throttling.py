from types import SimpleNamespace
from unittest.mock import patch
from uuid import UUID

from django.core.cache import cache
from django.test import SimpleTestCase, override_settings
from django.urls import reverse
from rest_framework.exceptions import AuthenticationFailed
from rest_framework.test import APIClient
from rest_framework.throttling import SimpleRateThrottle

from content.authentication import SupabaseStudentAuthentication
from content.models import TutorAvailabilitySlot


@override_settings(
    ALLOWED_HOSTS=["testserver"],
    CACHES={"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}},
)
class CatalogueThrottlingTests(SimpleTestCase):
    """Exercise the real auth and throttle dispatch without an external Auth server."""

    def setUp(self):
        super().setUp()
        self.addCleanup(cache.clear)
        cache.clear()
        self.client = APIClient()
        self.client.defaults["REMOTE_ADDR"] = "192.0.2.23"
        self.urls = tuple(reverse(name) for name in ("live-class-slots", "video-request-packages"))

        rates = patch.dict(SimpleRateThrottle.THROTTLE_RATES, {"anon": "1/min", "user": "1/min"})
        rates.start()
        self.addCleanup(rates.stop)

        slots = patch.object(TutorAvailabilitySlot.objects, "filter")
        queryset = slots.start().return_value
        queryset.select_related.return_value.exclude.return_value.distinct.return_value = queryset
        queryset.order_by.return_value.__getitem__.return_value = []
        self.addCleanup(slots.stop)

        known_students = {"student-1": UUID(int=1), "student-2": UUID(int=2)}

        def verify_fixture_token(token):
            if token not in known_students:
                raise AuthenticationFailed("The student session is invalid or expired.")
            return {
                "id": str(known_students[token]),
                "email": f"{token}@example.test",
                "email_confirmed_at": "2026-12-01T00:00:00Z",
            }

        validation = patch.object(SupabaseStudentAuthentication, "_validate_token", side_effect=verify_fixture_token)
        self.validate_token = validation.start()
        self.addCleanup(validation.stop)
        student_lookup = patch.object(
            SupabaseStudentAuthentication,
            "_get_or_create_student",
            side_effect=lambda _payload, user_id, _email: SimpleNamespace(pk=UUID(user_id), is_active=True),
        )
        student_lookup.start()
        self.addCleanup(student_lookup.stop)

    def test_verified_students_on_same_ip_have_independent_buckets(self):
        for url in self.urls:
            with self.subTest(url=url):
                cache.clear()
                self.assertEqual(
                    self.client.get(url, secure=True, HTTP_AUTHORIZATION="Bearer student-1").status_code, 200
                )
                self.assertEqual(
                    self.client.get(url, secure=True, HTTP_AUTHORIZATION="Bearer student-2").status_code, 200
                )
                self.assertEqual(
                    self.client.get(url, secure=True, HTTP_AUTHORIZATION="Bearer student-1").status_code, 429
                )

    def test_guest_reads_remain_public_and_limited_separately(self):
        first, second = self.urls
        self.assertEqual(self.client.get(first, secure=True).status_code, 200)
        self.assertEqual(self.client.get(second, secure=True).status_code, 429)
        self.validate_token.assert_not_called()
        self.assertEqual(self.client.get(second, secure=True, HTTP_AUTHORIZATION="Bearer student-1").status_code, 200)

    def test_invalid_bearer_is_not_treated_as_a_guest(self):
        for url in self.urls:
            with self.subTest(url=url):
                result = self.client.get(url, secure=True, HTTP_AUTHORIZATION="Bearer expired")
                self.assertEqual(result.status_code, 401)
                self.assertEqual(result.headers["WWW-Authenticate"], "Bearer")

    def test_guest_cannot_start_checkout(self):
        for name in ("live-class-checkout", "video-request-checkout"):
            with self.subTest(name=name):
                self.assertEqual(self.client.post(reverse(name), secure=True).status_code, 401)
