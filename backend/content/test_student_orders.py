from __future__ import annotations

import uuid
from datetime import timedelta
from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import SimpleTestCase
from django.urls import reverse
from django.utils import timezone
from rest_framework.test import APIRequestFactory, APITestCase

from content.authentication import SupabaseStudentPrincipal
from content.models import (
    Course,
    CourseCategory,
    LiveClassBooking,
    Payment,
    StudentRecord,
    TutorAvailabilitySlot,
)
from content.payfast_views import _request_ip


class StudentOrdersApiTests(APITestCase):
    def setUp(self):
        self.student = StudentRecord.objects.create(
            supabase_user_id=uuid.UUID("00000000-0000-4000-8000-000000000301"),
            email="orders.student@example.test",
            first_name="Orders",
            last_name="Student",
        )
        self.other = StudentRecord.objects.create(
            supabase_user_id=uuid.UUID("00000000-0000-4000-8000-000000000302"),
            email="orders.other@example.test",
            first_name="Other",
            last_name="Student",
        )
        category = CourseCategory.objects.create(name="Orders", slug="orders")
        self.course = Course.objects.create(
            category=category,
            title="Orders Mathematics",
            slug="orders-mathematics",
            short_description="Synthetic orders course",
            description="Synthetic course used only in automated tests.",
            curriculum="Synthetic",
            academic_level="Test",
            price=Decimal("950.00"),
            status=Course.Status.PUBLISHED,
        )
        tutor = get_user_model().objects.create_user(
            username="orders.tutor", first_name="Priya", last_name="Naidoo"
        )
        start = timezone.now() + timedelta(hours=3)
        self.slot = TutorAvailabilitySlot.objects.create(
            tutor=tutor,
            programme=TutorAvailabilitySlot.Programme.CAPS,
            subject=TutorAvailabilitySlot.Subject.MATHEMATICS,
            level="Grade 12",
            starts_at=start,
            ends_at=start + timedelta(hours=1),
            zoom_join_url="https://zoom.example.test/j/1234567890",
            is_active=True,
        )

    def authenticate(self, student):
        self.client.force_authenticate(
            user=SupabaseStudentPrincipal(
                student=student,
                supabase_user_id=str(student.supabase_user_id),
                email=student.email,
            )
        )

    def test_orders_list_only_the_authenticated_students_records(self):
        Payment.objects.create(
            reference="PAY-OWN-1",
            student=self.student,
            course=self.course,
            provider=Payment.Provider.PAYFAST,
            amount=Decimal("950.00"),
            status=Payment.Status.PENDING,
        )
        Payment.objects.create(
            reference="PAY-OTHER-1",
            student=self.other,
            course=self.course,
            provider=Payment.Provider.PAYFAST,
            amount=Decimal("950.00"),
            status=Payment.Status.PAID,
        )
        LiveClassBooking.objects.create(
            reference="LCB-own-booking-1",
            idempotency_key="own-booking-1",
            student=self.student,
            slot=self.slot,
            programme=self.slot.programme,
            subject=self.slot.subject,
            level=self.slot.level,
            topic="Quadratic equations",
        )

        self.authenticate(self.student)
        response = self.client.get(reverse("student-orders"), secure=True)

        self.assertEqual(response.status_code, 200)
        self.assertEqual([p["payment_reference"] for p in response.data["payments"]], ["PAY-OWN-1"])
        self.assertEqual(response.data["payments"][0]["amount"], "950.00")
        self.assertEqual(response.data["payments"][0]["course_title"], "Orders Mathematics")
        bookings = response.data["live_class_bookings"]
        self.assertEqual([b["booking_reference"] for b in bookings], ["LCB-own-booking-1"])
        self.assertEqual(bookings[0]["tutor"], "Priya Naidoo")
        # The Zoom link must never be exposed by the list endpoint.
        self.assertNotIn("zoom_join_url", bookings[0])

        self.authenticate(self.other)
        other = self.client.get(reverse("student-orders"), secure=True)
        self.assertEqual([p["payment_reference"] for p in other.data["payments"]], ["PAY-OTHER-1"])
        self.assertEqual(other.data["live_class_bookings"], [])

    def test_orders_require_authentication(self):
        response = self.client.get(reverse("student-orders"), secure=True)
        self.assertIn(response.status_code, (401, 403))


class PayFastRequestIpTests(SimpleTestCase):
    def request(self, forwarded=None, remote="10.0.0.9"):
        extra = {"REMOTE_ADDR": remote}
        if forwarded is not None:
            extra["HTTP_X_FORWARDED_FOR"] = forwarded
        return APIRequestFactory().post("/api/v1/payfast/itn/", {}, **extra)

    def test_legacy_behaviour_is_unchanged_when_hops_not_configured(self):
        with patch.dict("os.environ", {}, clear=False):
            request = self.request("1.1.1.1, 197.97.145.150")
            self.assertEqual(_request_ip(request), "1.1.1.1")

    def test_configured_hops_ignore_spoofed_leading_entries(self):
        with patch.dict("os.environ", {"PAYFAST_TRUSTED_PROXY_HOPS": "1"}):
            spoofed = self.request("197.97.145.150, 203.0.113.7")
            self.assertEqual(_request_ip(spoofed), "203.0.113.7")
            genuine = self.request("197.97.145.150")
            self.assertEqual(_request_ip(genuine), "197.97.145.150")

    def test_two_trusted_hops_use_second_from_last(self):
        with patch.dict("os.environ", {"PAYFAST_TRUSTED_PROXY_HOPS": "2"}):
            request = self.request("9.9.9.9, 197.97.145.150, 10.1.1.1")
            self.assertEqual(_request_ip(request), "197.97.145.150")

    def test_falls_back_to_remote_addr_without_forwarded_header(self):
        self.assertEqual(_request_ip(self.request(remote="203.0.113.50")), "203.0.113.50")
