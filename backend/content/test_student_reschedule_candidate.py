from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Barrier
from uuid import uuid4

from unittest.mock import Mock

from django.contrib.auth import get_user_model
from django.db import connections
from django.test import TransactionTestCase, override_settings
from django.urls import path, reverse
from django.utils import timezone
from rest_framework.test import APIClient

from amaris_cms.urls import urlpatterns as deployed_routes
from content.authentication import SupabaseStudentPrincipal
from content.models import LiveClassBooking, StudentRecord, StudentRescheduleRequest, TutorAvailabilitySlot
from content.services.live_classes import create_live_class_checkout, process_live_class_notification
from content.services.payments import PaymentSecurityError
from content.student_reschedule_candidate import StudentRescheduleCandidateView

urlpatterns = [
    path("__qa__/reschedule/<str:reference>/", StudentRescheduleCandidateView.as_view(), name="qa-reschedule"),
    *deployed_routes,
]


@override_settings(ROOT_URLCONF=__name__, STUDENT_RESCHEDULE_REQUESTS_ENABLED=True)
class StudentRescheduleCandidateTests(TransactionTestCase):
    def setUp(self):
        tutor = get_user_model().objects.create(username="synthetic-tutor")
        self.student = self.student_record("qa-student@example.test")
        self.other = self.student_record("qa-other@example.test")
        self.old_slot, self.new_slot = self.make_slot(tutor, 3), self.make_slot(tutor, 4)
        self.booking = LiveClassBooking.objects.create(
            reference="LCB-QA-PRESERVED", idempotency_key="qa-preserved-checkout", student=self.student,
            slot=self.old_slot, programme="caps", subject="mathematics", level="Grade 12",
            topic="Synthetic algebra", amount=250, currency="ZAR", status=LiveClassBooking.Status.CONFIRMED,
            paid_at=timezone.now(), gateway_verified_at=timezone.now(), provider_reference="QA-ONLY",
            invoice_number="INV-QA-PRESERVED", reminder_sent_at=timezone.now(),
        )
        self.url = reverse("qa-reschedule", args=(self.booking.reference,))

    @staticmethod
    def student_record(email):
        return StudentRecord.objects.create(
            supabase_user_id=uuid4(), email=email, first_name="Synthetic", last_name="Student",
        )

    @staticmethod
    def make_slot(tutor, days):
        start = timezone.now() + timedelta(days=days)
        return TutorAvailabilitySlot.objects.create(
            tutor=tutor, programme="caps", subject="mathematics", level="Grade 12", starts_at=start,
            ends_at=start + timedelta(hours=1), zoom_join_url="https://zoom.example.test/j/00000000000",
        )

    def move(self, student):
        client = APIClient()
        client.force_authenticate(SupabaseStudentPrincipal(
            student=student, supabase_user_id=str(student.supabase_user_id), email=student.email,
        ))
        return client.post(self.url, {"previous_slot_id": self.old_slot.pk, "slot_id": self.new_slot.pk},
                           format="json", secure=True)

    def test_paid_owner_uses_public_id_and_keeps_invoice_payment_and_identity(self):
        available = APIClient().get(reverse("live-class-slots"), secure=True)
        self.assertEqual(available.status_code, 200)
        self.assertIn(self.new_slot.pk, [item["id"] for item in available.json()])
        self.assertEqual(self.move(self.other).status_code, 404)
        self.assertEqual(self.move(self.student).status_code, 200)
        self.assertEqual(self.move(self.student).status_code, 409)
        self.booking.refresh_from_db()
        self.assertEqual(self.booking.slot_id, self.new_slot.pk)
        self.assertIsNone(self.booking.reminder_sent_at)
        self.assertEqual(self.booking.invoice_number, "INV-QA-PRESERVED")
        self.assertEqual(self.booking.provider_reference, "QA-ONLY")
        self.assertEqual(self.booking.reference, "LCB-QA-PRESERVED")
        self.assertIsNotNone(self.booking.gateway_verified_at)

    def test_manual_paid_timestamp_alone_cannot_reschedule(self):
        LiveClassBooking.objects.filter(pk=self.booking.pk).update(gateway_verified_at=None)
        self.assertEqual(self.move(self.student).status_code, 409)
        self.booking.refresh_from_db()
        self.assertEqual(self.booking.slot_id, self.old_slot.pk)

    def test_postgresql_concurrent_payfast_checkout_and_reschedule_never_double_book(self):
        if connections["default"].vendor != "postgresql":
            self.skipTest("Requires actual PostgreSQL row locking")
        start = Barrier(2, timeout=15)

        def payfast_checkout():
            try:
                start.wait()
                create_live_class_checkout(student=self.other, slot=self.new_slot, topic="Synthetic race",
                                           idempotency_key="qa-payfast-checkout-race")
                return True
            except PaymentSecurityError:
                return False
            finally:
                connections.close_all()

        def reschedule():
            try:
                start.wait()
                return self.move(self.student).status_code
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as pool:
            checkout = pool.submit(payfast_checkout)
            move = pool.submit(reschedule)
            opened, code = checkout.result(timeout=22), move.result(timeout=22)
        self.assertIn((opened, code), ((True, 409), (False, 200)))
        active = LiveClassBooking.objects.filter(
            slot=self.new_slot, status__in=(LiveClassBooking.Status.CONFIRMED, LiveClassBooking.Status.PENDING_PAYMENT)
        )
        self.assertEqual(active.count(), 1)

    def test_postgresql_competing_checkout_settlement_keeps_original_booking_in_place(self):
        if connections["default"].vendor != "postgresql":
            self.skipTest("Requires actual PostgreSQL row locking")
        checkout = create_live_class_checkout(student=self.other, slot=self.new_slot, topic="Synthetic pending",
                                              idempotency_key="qa-pending-payfast")
        start = Barrier(2, timeout=15)
        gateway = Mock()
        gateway.verify_notification.return_value = True
        callback = {
            "m_payment_id": checkout.booking_reference,
            "pf_payment_id": "QA-PAYFAST-PENDING-BOOKING",
            "payment_status": "COMPLETE",
            "amount_gross": "250.00",
            "custom_str1": str(self.other.supabase_user_id),
            "custom_str2": checkout.booking_reference,
        }

        def settle():
            try:
                start.wait()
                return process_live_class_notification(callback, gateway=gateway)
            finally:
                connections.close_all()

        def reschedule():
            try:
                start.wait()
                return self.move(self.student).status_code
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as pool:
            payment, move = pool.submit(settle), pool.submit(reschedule)
            result, code = payment.result(timeout=22), move.result(timeout=22)
        self.assertTrue(result.accepted)
        self.assertEqual(result.payment_status, LiveClassBooking.Status.CONFIRMED)
        gateway.verify_notification.assert_called_once_with(callback)
        self.assertEqual(code, 409)
        self.booking.refresh_from_db()
        self.assertEqual(self.booking.slot_id, self.old_slot.pk)
        self.assertEqual(LiveClassBooking.objects.get(reference=checkout.booking_reference).slot_id, self.new_slot.pk)

    def request_client(self, student):
        client = APIClient()
        client.force_authenticate(SupabaseStudentPrincipal(
            student=student, supabase_user_id=str(student.supabase_user_id), email=student.email,
        ))
        return client

    def request_route(self):
        return reverse("student-reschedule-request", args=(self.booking.reference,))

    def intent(self):
        return {"previous_slot_id": self.old_slot.pk, "slot_id": self.new_slot.pk}

    def test_pending_owner_request_and_cancel_never_modify_the_current_booking(self):
        owner = self.request_client(self.student)
        outsider = self.request_client(self.other)
        path = self.request_route()
        self.assertEqual(APIClient().get(path, secure=True).status_code, 401)
        self.assertEqual(outsider.get(path, secure=True).status_code, 404)
        self.assertEqual(outsider.post(path, self.intent(), format="json", secure=True).status_code, 404)
        info = owner.get(path, secure=True)
        self.assertEqual(info.status_code, 200)
        self.assertIn("no-store", info["Cache-Control"])
        self.assertEqual([item["id"] for item in info.json()["options"]], [self.new_slot.pk])
        self.assertNotIn(b"zoom.example.test", info.content)
        state = self.booking.reminder_sent_at
        for _ in range(2):
            result = owner.post(path, self.intent(), format="json", secure=True)
            self.assertEqual(result.status_code, 202)
            self.assertEqual(result.json()["pending"]["status"], "pending_provider_verification")
        self.assertEqual(StudentRescheduleRequest.objects.filter(booking=self.booking).count(), 1)
        self.assertEqual(outsider.delete(path, secure=True).status_code, 404)
        old_pending = result.json()["pending"]["id"]
        self.assertIsNone(owner.delete(path, {"request_id":old_pending}, format="json", secure=True).json()["pending"])
        self.assertIsNotNone(StudentRescheduleRequest.objects.get(booking=self.booking).cancelled_at)
        replacement = owner.post(path, self.intent(), format="json", secure=True).json()["pending"]["id"]
        self.assertNotEqual(old_pending, replacement)
        refused = owner.delete(path, {"request_id":old_pending}, format="json", secure=True)
        self.assertEqual(refused.status_code, 409)
        self.assertEqual(owner.get(path, secure=True).json()["pending"]["id"], replacement)
        self.booking.refresh_from_db()
        self.assertEqual(self.booking.slot_id, self.old_slot.pk)
        self.assertEqual(self.booking.reminder_sent_at, state)
        self.assertEqual(self.booking.invoice_number, "INV-QA-PRESERVED")
        self.assertEqual(self.booking.provider_reference, "QA-ONLY")

    def test_pending_requests_reject_stale_or_already_booked_times(self):
        client = self.request_client(self.student)
        path = self.request_route()
        stale = {"previous_slot_id": self.new_slot.pk, "slot_id": self.old_slot.pk}
        self.assertEqual(client.post(path, stale, format="json", secure=True).status_code, 409)
        create_live_class_checkout(student=self.other, slot=self.new_slot, topic="Synthetic competing hold",
                                   idempotency_key="qa-reschedule-hold")
        self.assertEqual(client.get(path, secure=True).json()["options"], [])
        self.assertEqual(client.post(path, self.intent(), format="json", secure=True).status_code, 409)
        self.assertFalse(StudentRescheduleRequest.objects.exists())

    def test_superuser_queue_is_readonly_and_hidden_from_unprivileged_staff(self):
        student = self.request_client(self.student)
        self.assertEqual(student.post(self.request_route(), self.intent(), format="json", secure=True).status_code, 202)
        path = reverse("admin:content_studentreschedulerequest_changelist")
        admin = APIClient()
        admin.force_login(get_user_model().objects.create_superuser("read-only-qa-superuser", email="qa-admin@example.test"))
        self.assertContains(admin.get(path, secure=True), self.booking.reference)
        ident = StudentRescheduleRequest.objects.get().pk
        detail = reverse("admin:content_studentreschedulerequest_change", args=(ident,))
        self.assertEqual(admin.post(detail, {"cancelled_at":"2030-01-01"}, secure=True).status_code, 403)
        admin.force_login(get_user_model().objects.create_user("read-only-qa-staff", is_staff=True))
        self.assertEqual(admin.get(path, secure=True).status_code, 403)

    @override_settings(STUDENT_RESCHEDULE_REQUESTS_ENABLED=False)
    def test_disabled_api_exposes_no_request_options(self):
        client = self.request_client(self.student)
        self.assertEqual(client.get(self.request_route(), secure=True).status_code, 404)
        self.assertEqual(client.post(self.request_route(), self.intent(), format="json", secure=True).status_code, 404)
        self.assertFalse(StudentRescheduleRequest.objects.exists())
