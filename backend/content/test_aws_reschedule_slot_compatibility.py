"""Verify rescheduling works with slot IDs issued by the public availability API."""
from datetime import timedelta
from unittest.mock import patch
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone
from rest_framework.test import APIClient

from content.authentication import SupabaseStudentPrincipal
from content.models import LiveClassBooking, StudentRecord, TutorAvailabilitySlot
from content.services.live_classes import create_live_class_checkout


class StudentRescheduleSlotCompatibilityTests(TestCase):
    def setUp(self):
        self.tutor = get_user_model().objects.create_user(
            username="isolated-reschedule-tutor",
            email="tutor@example.test",
        )
        self.student = self.make_student("student@example.test")
        self.other = self.make_student("other@example.test")
        self.original = self.make_slot(days=3)
        self.replacement = self.make_slot(days=4)
        checkout = create_live_class_checkout(
            student=self.student,
            slot=self.original,
            topic="Synthetic algebra",
            idempotency_key="reschedule-qa-001",
        )
        self.booking = LiveClassBooking.objects.get(reference=checkout.booking_reference)
        self.booking.status = LiveClassBooking.Status.CONFIRMED
        self.booking.paid_at = timezone.now()
        self.booking.gateway_verified_at = self.booking.paid_at
        self.booking.provider_reference = "synthetic-booking-payment"
        self.booking.invoice_number = "QA-SYNTHETIC-001"
        self.booking.reminder_sent_at = self.booking.paid_at
        self.booking.save()
        self.url = reverse("student-reschedule", kwargs={"reference": self.booking.reference})

    @staticmethod
    def make_student(email):
        return StudentRecord.objects.create(
            supabase_user_id=uuid4(),
            email=email,
            first_name="Synthetic",
            last_name="Student",
        )

    def make_slot(self, *, days):
        start = (timezone.now() + timedelta(days=days)).replace(microsecond=0)
        return TutorAvailabilitySlot.objects.create(
            tutor=self.tutor,
            programme="caps",
            subject="mathematics",
            level="Grade 12",
            starts_at=start,
            ends_at=start + timedelta(hours=1),
            zoom_join_url="https://zoom.example.test/j/123456789",
            is_active=True,
        )

    @staticmethod
    def authenticate(client, student):
        client.force_authenticate(
            SupabaseStudentPrincipal(
                student=student,
                supabase_user_id=str(student.supabase_user_id),
                email=student.email,
            )
        )

    def test_owner_moves_booking_using_public_api_slot_id_without_recharging(self):
        client = APIClient()
        availability = client.get(reverse("live-class-slots"), secure=True)
        self.assertEqual(availability.status_code, 200)
        issued_id = next(
            row["id"] for row in availability.json() if str(row["id"]) == str(self.replacement.pk)
        )
        self.authenticate(client, self.student)
        with (
            patch("content.reschedule_views.notify_reschedule.delay") as queue,
            self.captureOnCommitCallbacks(execute=True),
        ):
            updated = client.post(
                self.url,
                {"slot_id": issued_id, "reason": "Synthetic test"},
                format="json",
                secure=True,
            )
            self.assertEqual(updated.status_code, 200, updated.json())
            self.assertEqual(updated.json()["status"], "rescheduled")
        queue.assert_called_once_with(
            str(self.booking.pk), self.original.starts_at.isoformat(), "student", "Synthetic test"
        )
        self.booking.refresh_from_db()
        self.assertEqual(self.booking.slot_id, self.replacement.pk)
        self.assertEqual(self.booking.status, LiveClassBooking.Status.CONFIRMED)
        self.assertEqual(self.booking.provider_reference, "synthetic-booking-payment")
        self.assertEqual(self.booking.invoice_number, "QA-SYNTHETIC-001")
        self.assertEqual(self.booking.paid_at, self.booking.gateway_verified_at)
        self.assertIsNotNone(self.booking.gateway_verified_at)
        self.assertIsNone(self.booking.reminder_sent_at)

    def test_non_owner_and_nonpositive_slot_are_denied_without_notification(self):
        client = APIClient()
        self.authenticate(client, self.other)
        with (
            patch("content.reschedule_views.notify_reschedule.delay") as queue,
            self.captureOnCommitCallbacks(execute=True),
        ):
            private = client.post(self.url, {"slot_id": self.replacement.pk}, format="json", secure=True)
            self.assertEqual(private.status_code, 404)
            self.authenticate(client, self.student)
            invalid = client.post(self.url, {"slot_id": 0}, format="json", secure=True)
            self.assertEqual(invalid.status_code, 400)
        queue.assert_not_called()
        self.booking.refresh_from_db()
        self.assertEqual(self.booking.slot_id, self.original.pk)
