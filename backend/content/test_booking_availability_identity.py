from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import patch
from uuid import UUID

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from rest_framework.exceptions import AuthenticationFailed
from rest_framework.test import APIClient
from rest_framework.throttling import SimpleRateThrottle

from .authentication import SupabaseStudentAuthentication
from .models import LiveClassBooking, TutorAvailabilitySlot


@override_settings(ALLOWED_HOSTS=["testserver"])
class BookingAvailabilityIdentityTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        tutor = get_user_model().objects.create_user(username="availability-qa")
        start = timezone.now() + timedelta(days=1)
        cls.slot = TutorAvailabilitySlot.objects.create(
            tutor=tutor, programme="caps", subject="mathematics", level="Grade 12",
            starts_at=start, ends_at=start + timedelta(hours=2), is_active=True,
        )

    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        self.client = APIClient()
        self.client.defaults["REMOTE_ADDR"] = "192.0.2.23"
        self.url = reverse("live-class-slots") + "?programme=caps&subject=mathematics"
        self.enterContext(patch.dict(SimpleRateThrottle.THROTTLE_RATES, {"anon": "1/min", "user": "1/min"}))
        self.verify = self.enterContext(patch.object(
            SupabaseStudentAuthentication, "_validate_token", side_effect=self.identity,
        ))
        self.enterContext(patch.object(
            SupabaseStudentAuthentication, "_get_or_create_student",
            side_effect=lambda _payload, uid, _email: SimpleNamespace(pk=UUID(str(uid)), is_active=True),
        ))

    @staticmethod
    def identity(token):
        if token not in {"student-a", "student-b"}:
            raise AuthenticationFailed("Invalid test session.")
        return {"id": str(UUID(int=1 if token == "student-a" else 2)),
                "email": token + "@example.test", "email_confirmed_at": "2026-12-01T00:00:00Z"}

    def get_slots(self, actor=None):
        auth = {"HTTP_AUTHORIZATION": f"Bearer {actor}"} if actor else {}
        return self.client.get(self.url, secure=True, **auth)

    def test_students_on_one_egress_ip_keep_separate_limits(self):
        for actor in ("student-a", "student-b"):
            response = self.get_slots(actor)
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.json()[0]["id"], self.slot.pk)
            self.assertEqual(response.json()[0]["price"], "500.00")
            self.assertEqual(response.headers["Cache-Control"], "private, no-store")
            self.assertIn("Authorization", response.headers["Vary"])
        self.assertEqual(self.get_slots("student-a").status_code, 429)
        self.assertEqual(LiveClassBooking.objects.count(), 0)

    def test_guests_remain_public_and_independently_limited(self):
        guest = self.get_slots()
        self.assertEqual(guest.status_code, 200)
        self.assertIn("Authorization", guest.headers["Vary"])
        self.assertEqual(self.get_slots().status_code, 429)
        self.verify.assert_not_called()
        self.assertEqual(self.get_slots("student-a").status_code, 200)

    def test_expired_token_does_not_fall_back_to_guest(self):
        expired = self.get_slots("expired")
        self.assertEqual(expired.status_code, 401)
        self.assertEqual(expired.headers["WWW-Authenticate"], "Bearer")
        self.assertEqual(self.get_slots().status_code, 200)
