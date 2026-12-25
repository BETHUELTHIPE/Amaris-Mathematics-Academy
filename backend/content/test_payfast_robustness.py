import os
import uuid
from datetime import timedelta
from decimal import Decimal
from unittest.mock import patch
from urllib.error import URLError

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core import mail
from django.core.cache import cache
from django.db import connection
from django.test import SimpleTestCase, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from rest_framework.test import APIClient

from content.authentication import SupabaseStudentPrincipal
from content.models import LiveClassBooking, StudentRecord, TutorAvailabilitySlot, VideoRequest
from content.payment_models import PaymentWebhookEvent
from content.services.live_classes import create_live_class_checkout, process_live_class_notification
from content.services.payments import (
    HttpPayFastVerificationGateway,
    PaymentSecurityError,
    _payfast_credentials,
    generate_payfast_signature,
    payfast_checkout,
)
from content.services.video_requests import create_video_request_checkout, process_video_request_notification
from content.tasks import alert_payfast_payments

PAYFAST_IP = "197.97.145.145"
LIVE = {
    "PAYFAST_MODE": "live",
    "PAYFAST_MERCHANT_ID": "99990001",
    "PAYFAST_MERCHANT_KEY": "synthetic-key",
    "PAYFAST_PASSPHRASE": "synthetic-passphrase",
    "PUBLIC_API_URL": "https://api.example.test",
}


class Gateway:
    def __init__(self, answer=True):
        self.answer = answer

    def verify_notification(self, payload):
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer


class PayFastSettingsTests(SimpleTestCase):
    def checkout(self, **changes):
        student = StudentRecord(
            supabase_user_id=uuid.uuid4(), email="student@example.test", first_name="Amara ~", last_name="Ndlovu"
        )
        values = {
            "student": student,
            "reference": "PF-synthetic-1",
            "amount": Decimal("950.00"),
            "item_name": "Algebra ~ part 1 " + "x" * 82 + " and more",
            "service": "algebra",
            "return_url": "https://www.example.test/payments/pending",
            "cancel_url": "https://www.example.test/payments/cancelled",
        }
        return payfast_checkout(**{**values, **changes})

    def test_live_payments_need_complete_non_sandbox_credentials(self):
        with patch.dict(os.environ, LIVE, clear=True):
            self.assertEqual(_payfast_credentials()[0], "99990001")
        for broken in ({"PAYFAST_PASSPHRASE": ""}, {"PAYFAST_MERCHANT_KEY": ""}, {"PAYFAST_MERCHANT_ID": "10000100"}):
            with self.subTest(broken=broken), patch.dict(os.environ, {**LIVE, **broken}, clear=True):
                with self.assertRaises(PaymentSecurityError):
                    _payfast_credentials()

    def test_blank_sandbox_settings_use_the_shared_test_merchant_but_half_settings_fail(self):
        blank = {"PAYFAST_MERCHANT_ID": "", "PAYFAST_MERCHANT_KEY": "", "PAYFAST_PASSPHRASE": ""}
        with patch.dict(os.environ, blank, clear=True):
            self.assertTrue(all(_payfast_credentials()))
        with patch.dict(os.environ, {"PAYFAST_MERCHANT_ID": "99990001"}, clear=True):
            with self.assertRaises(PaymentSecurityError):
                _payfast_credentials()

    def test_every_live_checkout_needs_https_addresses(self):
        with patch.dict(os.environ, LIVE, clear=True):
            url, fields = self.checkout()
            self.assertEqual(url, "https://www.payfast.co.za/eng/process")
            self.assertEqual(fields["notify_url"], "https://api.example.test/api/v1/payfast/itn/")
            with self.assertRaises(PaymentSecurityError):
                self.checkout(return_url="http://localhost:3000/payments/pending")
        with (
            patch.dict(os.environ, {**LIVE, "PUBLIC_API_URL": ""}, clear=True),
            self.assertRaises(PaymentSecurityError),
        ):
            self.checkout()

    def test_posted_fields_are_exactly_the_signed_ones(self):
        with patch.dict(os.environ, LIVE, clear=True):
            _, fields = self.checkout()
        for value in fields.values():
            self.assertEqual(value, value.strip())
        self.assertEqual(fields["signature"], generate_payfast_signature(fields, "synthetic-passphrase"))
        # PHP, which PayFast uses, writes "~" as "%7E".
        self.assertNotEqual(generate_payfast_signature({"a": "~"}), generate_payfast_signature({"a": "-"}))
        self.assertEqual(generate_payfast_signature({"a": "~"}), "10637ca8c58f81318d2981db367392b6")

    def test_amounts_payfast_refuses_never_reach_it(self):
        with patch.dict(os.environ, {}, clear=True), self.assertRaisesMessage(PaymentSecurityError, "below R5.00"):
            self.checkout(amount=Decimal("4.99"))

    def test_wrong_settings_ask_payfast_to_send_the_notification_again(self):
        with patch.dict(os.environ, {"PAYFAST_MODE": "live"}, clear=True), self.assertRaises(ConnectionError):
            HttpPayFastVerificationGateway().verify_notification({"merchant_id": "99990001"})


@override_settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend")
class PayFastOrderTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        users = get_user_model().objects
        users.create_superuser(username="owner", email="owner@example.test", password=None)
        starts_at = (timezone.now() + timedelta(days=1)).replace(second=0, microsecond=0)
        cls.slot = TutorAvailabilitySlot.objects.create(
            tutor=users.create_user(username="tutor"),
            programme="caps",
            subject="mathematics",
            level="Grade 12",
            starts_at=starts_at,
            ends_at=starts_at + timedelta(hours=1),
            zoom_join_url="https://zoom.us/j/123456789",
        )
        cls.student, cls.other = (
            StudentRecord.objects.create(
                supabase_user_id=uuid.uuid4(), email=f"{name}@example.test", first_name=name, last_name="Student"
            )
            for name in ("First", "Second")
        )

    def setUp(self):
        cache.clear()

    def client_for(self, student):
        client = APIClient()
        client.force_authenticate(SupabaseStudentPrincipal(student, str(student.supabase_user_id), student.email))
        return client

    def booking(self):
        checkout = create_live_class_checkout(
            student=self.student, slot=self.slot, topic="Algebra", idempotency_key="robust-class-1"
        )
        return LiveClassBooking.objects.get(reference=checkout.booking_reference)

    def video(self):
        checkout = create_video_request_checkout(
            student=self.student,
            programme="caps",
            subject="mathematics",
            level="Grade 12",
            topic="Calculus",
            request_type="chapter_topic",
            instructions="",
            explanation_style="",
            preferred_duration_minutes=60,
            idempotency_key="robust-video-1",
        )
        return VideoRequest.objects.get(reference=checkout.request_reference)

    def notify(self, order, payment_id="1001", status="COMPLETE", answer=True, **changes):
        process = (
            process_live_class_notification
            if isinstance(order, LiveClassBooking)
            else process_video_request_notification
        )
        payload = {
            "m_payment_id": order.reference,
            "pf_payment_id": payment_id,
            "payment_status": status,
            "amount_gross": f"{order.amount:.2f}",
            "custom_str1": str(order.student.supabase_user_id),
            "custom_str2": order.reference,
            **changes,
        }
        result = process(payload, gateway=Gateway(answer))
        order.refresh_from_db()
        return result

    def test_paystack_is_gone_but_the_previous_version_can_still_read_its_columns(self):
        self.assertNotIn("paystack", str(LiveClassBooking.PaymentProvider.choices).lower())
        with connection.cursor() as cursor:
            columns = {
                column.name
                for column in connection.introspection.get_table_description(cursor, LiveClassBooking._meta.db_table)
            }
        self.assertLessEqual({"paystack_checkout_url", "paystack_mode"}, columns)
        self.assertEqual(APIClient().post("/api/v1/paystack/webhook/", {}, secure=True).status_code, 404)

    def test_paying_again_after_a_failed_attempt_completes_a_video_request(self):
        video = self.video()
        self.notify(video, "1001", "PENDING")
        self.assertTrue(self.notify(video, "1002").accepted)
        self.assertEqual((video.status, video.provider_reference), (VideoRequest.Status.QUEUED, "1002"))
        self.assertFalse(self.notify(video, "1001", "FAILED").accepted)
        self.assertEqual(video.status, VideoRequest.Status.QUEUED)

    def test_payment_for_a_cancelled_video_is_kept_for_review_and_reported_once(self):
        video = self.video()
        self.notify(video, "1001", "FAILED")
        self.assertEqual(video.status, VideoRequest.Status.CANCELLED)
        self.assertTrue(self.notify(video, "1002").accepted)
        self.assertEqual(video.status, VideoRequest.Status.PAYMENT_REVIEW)
        self.assertEqual(alert_payfast_payments.run(), 1)
        self.assertEqual(alert_payfast_payments.run(), 0)
        self.assertEqual(mail.outbox[0].to, ["owner@example.test"])
        self.assertIn(video.reference, mail.outbox[0].body)
        self.assertIn("after the order had ended", mail.outbox[0].body)

    def test_a_second_charge_for_a_paid_order_is_verified_and_reported(self):
        for order in (self.booking(), self.video()):
            with self.subTest(order=order.reference):
                self.assertTrue(self.notify(order, f"{order.reference}-1").accepted)
                paid_status = order.status
                result = self.notify(order, f"{order.reference}-2")
                self.assertEqual((result.accepted, result.reason, result.verified), (False, "already_paid", True))
                self.assertEqual((order.status, order.provider_reference), (paid_status, f"{order.reference}-1"))
        self.assertEqual(alert_payfast_payments.run(), 2)
        self.assertIn("paid twice", mail.outbox[0].body)

    def test_a_repeated_notification_never_reopens_a_completed_class(self):
        booking = self.booking()
        self.notify(booking)
        LiveClassBooking.objects.filter(pk=booking.pk).update(status=LiveClassBooking.Status.COMPLETED)
        result = self.notify(booking)
        self.assertEqual((result.accepted, result.duplicate), (True, True))
        self.assertEqual(booking.status, LiveClassBooking.Status.COMPLETED)
        event = PaymentWebhookEvent.objects.get()
        self.assertEqual((event.state, event.attempts, event.last_error_code), ("processed", 2, ""))

    def test_an_unanswered_check_is_reported_only_if_payfast_never_gets_through(self):
        booking = self.booking()
        self.assertTrue(self.notify(booking, answer=ConnectionError()).retryable)
        self.assertEqual(alert_payfast_payments.run(), 0)
        PaymentWebhookEvent.objects.update(created_at=timezone.now() - timedelta(hours=2))
        with patch("django.core.mail.EmailMultiAlternatives.send", side_effect=OSError), self.assertRaises(OSError):
            alert_payfast_payments.run()
        self.assertEqual(alert_payfast_payments.run(), 1)
        self.assertTrue(self.notify(booking).accepted)
        self.assertEqual(booking.status, LiveClassBooking.Status.CONFIRMED)
        self.assertEqual(PaymentWebhookEvent.objects.get().state, "processed")

    @override_settings(
        STORAGES={
            **settings.STORAGES,
            "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
        }
    )
    def test_admin_lists_payments_that_need_attention_in_plain_words(self):
        booking = self.booking()
        self.notify(booking, amount_gross="1.00")
        self.client.force_login(get_user_model().objects.get(username="owner"))
        page = self.client.get(
            reverse("admin:content_paymentwebhookevent_changelist"), {"attention": "yes"}, secure=True
        )
        self.assertContains(page, booking.reference)
        self.assertContains(page, "The amount paid is not the price of the order.")

    def test_only_the_owner_can_reopen_an_unpaid_video_request(self):
        video = self.video()
        url = reverse("video-request-checkout-resume", args=[video.reference])
        self.assertEqual(self.client_for(self.other).post(url, secure=True).status_code, 404)
        response = self.client_for(self.student).post(url, secure=True)
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.json()["fields"]["m_payment_id"], video.reference)
        self.assertEqual(response.json()["fields"]["amount"], "450.00")
        self.notify(video)
        self.assertEqual(self.client_for(self.student).post(url, secure=True).status_code, 400)

    def test_a_student_waiting_for_payfast_can_keep_checking_a_video_request(self):
        video = self.video()
        url = reverse("video-request-status", args=[video.reference])
        client = self.client_for(self.student)
        self.assertEqual({client.get(url, secure=True).status_code for _ in range(30)}, {200})

    def test_payfast_is_never_rate_limited_and_other_senders_are_refused(self):
        client = APIClient()
        url = reverse("payfast-itn")
        body = {"m_payment_id": "PF-unknown-1", "pf_payment_id": "1", "payment_status": "COMPLETE"}
        statuses = {
            client.post(url, body, secure=True, HTTP_X_FORWARDED_FOR=PAYFAST_IP).status_code for _ in range(125)
        }
        self.assertEqual(statuses, {400})
        self.assertEqual(client.post(url, body, secure=True, HTTP_X_FORWARDED_FOR="8.8.8.8").status_code, 403)
        self.assertEqual(
            client.post(url, body, format="json", secure=True, HTTP_X_FORWARDED_FOR=PAYFAST_IP).status_code, 415
        )

    def test_payfast_outage_answers_503_so_the_notification_is_sent_again(self):
        booking = self.booking()
        fields = {
            "m_payment_id": booking.reference,
            "pf_payment_id": "77",
            "payment_status": "COMPLETE",
            "merchant_id": "99990001",
        }
        with patch.dict(
            os.environ,
            {"PAYFAST_MERCHANT_ID": "99990001", "PAYFAST_MERCHANT_KEY": "k", "PAYFAST_PASSPHRASE": "p"},
        ):
            fields["signature"] = generate_payfast_signature(fields, "p")
            with patch("content.services.payments.urlopen", side_effect=URLError("down")):
                response = APIClient().post(
                    reverse("payfast-itn"), fields, secure=True, HTTP_X_FORWARDED_FOR=PAYFAST_IP
                )
        self.assertEqual(response.status_code, 503)
        self.assertEqual(PaymentWebhookEvent.objects.get().state, "retryable")
