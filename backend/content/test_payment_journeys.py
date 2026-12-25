"""Every paid order from checkout to the last email, through the real API and a signed PayFast notification.

Only PayFast's own answer to "did you send this?" is simulated.
"""

import hashlib
import uuid
from datetime import timedelta
from decimal import Decimal
from io import BytesIO
from unittest.mock import patch
from urllib.parse import urlencode

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core import mail
from django.core.cache import cache
from django.core.mail import EmailMessage
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from rest_framework.test import APIClient

from content.authentication import SupabaseStudentPrincipal
from content.models import (
    Course,
    CourseCategory,
    Enrollment,
    LiveClassBooking,
    Payment,
    StudentRecord,
    TutorAvailabilitySlot,
    TutorRecord,
    VideoRequest,
)
from content.payment_models import NotificationOutbox, PaymentWebhookEvent, StudentAlert
from content.services.live_class_requests import answer_request
from content.services.payments import (
    PAYFAST_SANDBOX_PASSPHRASE,
    _fulfill_verified_payment,
    _notification_parameter_string,
    _php_urlencode,
)
from content.tasks import (
    alert_payfast_payments,
    deliver_student_alerts,
    deliver_transactional_email,
    deliver_video_request_notifications,
    expire_live_class_holds,
    expire_unpaid_video_requests,
)
from content.tutor_finance_models import TutorEarning

PAYFAST_IP = "197.97.145.145"
KINDS = ("course", "live_class", "video_request")


def signed(payload):
    material = f"{_notification_parameter_string(payload)}&passphrase={_php_urlencode(PAYFAST_SANDBOX_PASSPHRASE)}"
    return {**payload, "signature": hashlib.md5(material.encode()).hexdigest()}


@override_settings(
    EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend",
    PUBLIC_SITE_URL="https://academy.example.test",
    LIVE_CLASS_RECORDING_ENABLED=False,
    STORAGES={
        **settings.STORAGES,
        "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
    },
)
class PaymentJourneyTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        users = get_user_model().objects
        users.create_superuser(username="owner", email="owner@example.test", password=None)
        cls.tutor = users.create_user(username="tutor", email="tutor@example.test", first_name="Thandi")
        cls.tutor.groups.add(Group.objects.get_or_create(name="Tutors")[0])
        # Already in the register, so no email about a tutor number joins the ones counted here.
        TutorRecord.objects.create(tutor=cls.tutor, name="tutor", email=cls.tutor.email)
        starts_at = (timezone.now() + timedelta(days=2)).replace(minute=0, second=0, microsecond=0)
        cls.slot = TutorAvailabilitySlot.objects.create(
            tutor=cls.tutor,
            programme="caps",
            subject="mathematics",
            level="Grade 12",
            starts_at=starts_at,
            ends_at=starts_at + timedelta(hours=1),
            zoom_join_url="https://us05web.zoom.us/j/12345678901",
        )
        cls.course = Course.objects.create(
            title="Algebra",
            slug="algebra",
            category=CourseCategory.objects.create(name="Mathematics", slug="maths"),
            curriculum="CAPS",
            academic_level="Grade 12",
            short_description="Algebra",
            description="Algebra",
            price="950.00",
            status=Course.Status.PUBLISHED,
            is_published=True,
        )
        cls.student = StudentRecord.objects.create(
            supabase_user_id=uuid.uuid4(),
            email="student@example.test",
            first_name="Amara",
            last_name="Ndlovu",
            curriculum="caps",
            academic_level="Grade 12",
        )

    def setUp(self):
        cache.clear()
        self.api = APIClient()
        self.api.force_authenticate(
            SupabaseStudentPrincipal(self.student, str(self.student.supabase_user_id), self.student.email, True)
        )
        # Invoices are kept in private storage, which has its own tests.
        invoice = patch("content.tasks.archive_invoice_pdf", return_value=b"%PDF-1.4 synthetic")
        invoice.start()
        self.addCleanup(invoice.stop)

    def checkout(self, kind):
        """Start an order the way the website does, and return the fields posted to PayFast."""
        lesson = {"programme": "caps", "subject": "mathematics", "level": "Grade 12", "topic": "Calculus"}
        path, data, encoding = {
            "course": ("student-checkout", {"course_slug": "algebra"}, "json"),
            "live_class": ("live-class-checkout", {"slot_id": str(self.slot.pk), "topic": "Calculus"}, "json"),
            "video_request": (
                "video-request-checkout",
                {**lesson, "request_type": "chapter_topic", "preferred_duration_minutes": 60},
                "multipart",
            ),
        }[kind]
        response = self.api.post(
            reverse(path), {**data, "idempotency_key": f"journey-{kind}"}, format=encoding, secure=True
        )
        self.assertEqual(response.status_code, 201, response.content)
        return response.json()["fields"]

    def payfast(self, fields, status="COMPLETE", payment_id="5001", valid=True, **changes):
        """The notification PayFast's server sends for these checkout fields."""
        payload = signed(
            {
                "m_payment_id": fields["m_payment_id"],
                "pf_payment_id": payment_id,
                "payment_status": status,
                "item_name": fields["item_name"],
                "amount_gross": fields["amount"],
                "custom_str1": fields["custom_str1"],
                "custom_str2": fields["custom_str2"],
                "merchant_id": fields["merchant_id"],
                **changes,
            }
        )
        with patch(
            "content.services.payments.urlopen", side_effect=lambda *a, **k: BytesIO(b"VALID" if valid else b"INVALID")
        ):
            return APIClient().post(
                reverse("payfast-itn"),
                urlencode(payload),
                content_type="application/x-www-form-urlencoded",
                HTTP_X_FORWARDED_FOR=PAYFAST_IP,
                secure=True,
            )

    def order(self, kind):
        model = {"course": Payment, "live_class": LiveClassBooking, "video_request": VideoRequest}[kind]
        return model.objects.get()

    def page(self, kind):
        """What the page the student returns to is told."""
        name, reference = {
            "course": ("student-payment-status", self.order(kind).reference),
            "live_class": ("live-class-booking-status", self.order(kind).reference),
            "video_request": ("video-request-status", self.order(kind).reference),
        }[kind]
        return self.api.get(reverse(name, args=[reference]), secure=True).json()

    def dashboard(self):
        rows = self.api.get(reverse("student-notifications"), secure=True).json()
        return [row["title"] for row in rows]

    def emails(self):
        """Send everything that is waiting, and return the subjects the student received."""
        mail.outbox.clear()
        deliver_student_alerts.run()
        return [message.subject for message in mail.outbox if message.to == [self.student.email]]

    def test_paid_orders_open_and_are_confirmed_once(self):
        for kind in KINDS:
            fields = self.checkout(kind)
            self.assertEqual([self.payfast(fields).status_code for _ in range(2)], [200, 200])
            self.assertIn(self.page(kind)["status"], {"paid", "confirmed", "queued"})
            self.assertEqual(self.emails(), [], "the order's own confirmation is the only email")
        self.assertTrue(Enrollment.objects.filter(student=self.student, status="active").exists())
        self.assertEqual(NotificationOutbox.objects.count(), 1)
        mail.outbox.clear()
        deliver_transactional_email.run()
        deliver_video_request_notifications.run()
        subjects = " ".join(message.subject for message in mail.outbox)
        self.assertIn("payment confirmed — Algebra", subjects)
        self.assertIn("video request paid and queued", subjects)

    def test_a_slow_payment_is_explained_and_then_completes(self):
        for kind in KINDS:
            fields = self.checkout(kind)
            self.assertEqual(self.payfast(fields, "PENDING").status_code, 200)
            page = self.page(kind)
            self.assertTrue(page.get("processing") or page.get("payment_processing"))
            self.assertEqual(self.emails(), ["PayFast is processing your payment | Amaris"])
            self.assertIn("Please do not pay again", mail.outbox[0].body)
            self.assertEqual(self.payfast(fields).status_code, 200)
            self.assertIn(self.page(kind)["status"], {"paid", "confirmed", "queued"})
        self.assertIn("PayFast is processing your payment", self.dashboard())

    def test_a_failed_payment_tells_the_student_what_to_do_next(self):
        for kind in KINDS:
            for status in ("FAILED", "CANCELLED") if kind == "course" else ("FAILED",):
                fields = self.checkout(kind)
                self.assertEqual(self.payfast(fields, status, payment_id=f"{kind}-{status}").status_code, 200)
                self.payfast(fields, status, payment_id=f"{kind}-{status}")
                page = self.page(kind)
                self.assertIn(page["status"], {"failed", "cancelled"})
                self.assertEqual(self.emails(), ["Your payment did not go through | Amaris"])
                self.assertIn("https://academy.example.test/", mail.outbox[0].body)
                if kind != "course":
                    self.assertTrue(page["payment_failed"])
        self.assertEqual(self.dashboard().count("Your payment did not go through"), 4)

    def test_a_course_can_be_paid_after_a_failed_try(self):
        self.payfast(self.checkout("course"), "FAILED", payment_id="1")
        fields = self.checkout("course")
        self.assertEqual(self.payfast(fields, payment_id="2").status_code, 200)
        self.assertEqual(self.page("course")["status"], "paid")

    def test_paying_twice_tells_the_student_and_the_super_admin(self):
        for kind in KINDS:
            fields = self.checkout(kind)
            self.payfast(fields, payment_id=f"{kind}-1")
            self.assertEqual(self.payfast(fields, payment_id=f"{kind}-2").status_code, 400)
            self.payfast(fields, payment_id=f"{kind}-2")
            self.assertIn(self.page(kind)["status"], {"paid", "confirmed", "queued"})
            self.assertEqual(self.emails(), ["You paid twice | Amaris"])
        mail.outbox.clear()
        self.assertEqual(alert_payfast_payments.run(), 3)
        self.assertEqual(mail.outbox[0].to, ["owner@example.test"])

    def test_a_wrong_amount_never_opens_the_order_but_is_not_silent(self):
        for kind in KINDS:
            fields = self.checkout(kind)
            self.assertEqual(self.payfast(fields, payment_id=kind, amount_gross="5.00").status_code, 400)
            self.assertNotIn(self.page(kind)["status"], {"paid", "confirmed", "queued"})
            self.assertEqual(self.emails(), ["We received your payment and are checking it | Amaris"])
        self.assertEqual(alert_payfast_payments.run(), 3)

    def test_money_after_the_order_closed_goes_to_a_person(self):
        long_ago = timezone.now() - timedelta(days=30)
        fields = {kind: self.checkout(kind) for kind in KINDS}
        Payment.objects.update(created_at=long_ago)
        LiveClassBooking.objects.update(hold_expires_at=long_ago)
        VideoRequest.objects.update(payment_expires_at=long_ago)
        expire_live_class_holds.run()
        expire_unpaid_video_requests.run()
        self.assertEqual(
            set(self.emails()), {"Your class was not paid in time | Amaris", "Your video request was closed | Amaris"}
        )
        for kind in KINDS:
            self.payfast(fields[kind], payment_id=kind)
            self.assertEqual(self.emails(), ["We received your payment and are checking it | Amaris"])
            page = self.page(kind)
            self.assertTrue(page.get("needs_review") or page["status"] == "payment_review")
        self.assertEqual(alert_payfast_payments.run(), 3)

    def test_a_made_up_notification_changes_nothing_and_tells_nobody(self):
        for kind in KINDS:
            fields = self.checkout(kind)
            before = self.page(kind)
            self.assertEqual(self.payfast(fields, valid=False).status_code, 400)
            self.assertEqual(self.payfast(fields, payment_id="7", merchant_id="1").status_code, 400)
            self.assertEqual(self.page(kind), before)
        self.assertEqual(self.emails(), [])

    def test_an_unfinished_checkout_gets_one_reminder(self):
        self.checkout("course")
        self.checkout("video_request")
        self.assertEqual(self.emails(), [])
        for model in (Payment, VideoRequest):
            model.objects.update(created_at=timezone.now() - timedelta(hours=2))
        self.assertEqual(
            set(self.emails()),
            {"Your course is waiting for payment | Amaris", "Your video request is waiting for payment | Amaris"},
        )
        self.assertEqual(self.emails(), [])

    def test_no_reminder_for_a_course_paid_in_another_try(self):
        fields = self.checkout("course")
        Payment.objects.create(
            reference="PF-other", student=self.student, course=self.course, provider="payfast", amount=950
        )
        self.payfast(fields)
        Payment.objects.update(created_at=timezone.now() - timedelta(hours=2))
        self.assertEqual(self.emails(), [])

    def test_a_requested_class_is_explained_from_booking_to_payment(self):
        starts_at = (timezone.localtime() + timedelta(days=5)).replace(hour=10, minute=0, second=0, microsecond=0)
        request = {
            "tutor_id": self.tutor.pk,
            "programme": "caps",
            "subject": "mathematics",
            "level": "Grade 12",
            "topic": "Calculus",
            "starts_at": starts_at.isoformat(),
            "duration_hours": 1,
            "idempotency_key": "journey-request",
        }
        response = self.api.post(reverse("live-class-requests"), request, format="json", secure=True)
        self.assertEqual(response.status_code, 201, response.content)
        self.assertEqual(self.emails(), ["Your booking was sent to your tutor | Amaris"])
        self.assertIn("You pay only after your tutor accepts", mail.outbox[0].body)
        booking = answer_request(
            tutor=self.tutor,
            reference=response.json()["booking_reference"],
            accept=True,
            zoom_join_url="https://us05web.zoom.us/j/12345678901",
        )
        checkout = self.api.post(reverse("live-class-checkout-resume", args=[booking.reference]), secure=True)
        self.assertEqual(checkout.status_code, 201, checkout.content)
        self.assertEqual(self.payfast(checkout.json()["fields"]).status_code, 200)
        self.assertEqual(self.page("live_class")["status"], "confirmed")

    def test_every_later_step_of_a_paid_video_is_reported_to_the_student_and_its_tutor(self):
        self.payfast(self.checkout("video_request"))
        deliver_video_request_notifications.run()
        steps = (
            (VideoRequest.Status.TUTOR_ASSIGNED, "A tutor will make your video | Amaris"),
            (VideoRequest.Status.PROCESSING, "Your video is recorded and being checked | Amaris"),
        )
        for status, subject in steps:
            VideoRequest.objects.update(status=status, assigned_tutor=self.tutor)
            self.assertEqual(self.emails(), [subject])
        VideoRequest.objects.update(status=VideoRequest.Status.REVIEW)
        self.assertEqual(self.emails(), [])
        tutor = StudentAlert.objects.get(recipient="tutor@example.test")
        self.assertEqual((tutor.title, tutor.student), ("You have a paid video to make", None))
        self.assertNotIn("You have a paid video to make", self.dashboard())

    def test_one_bad_address_does_not_stop_the_other_students(self):
        self.payfast(self.checkout("course"), "FAILED", payment_id="1")
        other = StudentRecord.objects.create(
            supabase_user_id=uuid.uuid4(), email="broken@example.test", first_name="B", last_name="B"
        )
        for number, student in enumerate((other, self.student)):
            payment = Payment.objects.create(
                reference=f"PF-direct-{number}",
                student=student,
                course=self.course,
                provider="payfast",
                amount=950,
                status="paid",
                gateway_verified_at=timezone.now(),
            )
            _fulfill_verified_payment(payment)
        StudentAlert.objects.create(
            student=other, key="broken:first", category="payment", title="T", message="M", recipient=other.email
        )
        real_send = EmailMessage.send

        def send(message, *args, **kwargs):
            if message.to == ["broken@example.test"]:
                raise OSError("mailbox refused")
            return real_send(message, *args, **kwargs)

        mail.outbox.clear()
        with patch.object(EmailMessage, "send", send):
            with self.assertRaises(OSError):
                deliver_transactional_email.run()
            self.assertEqual(deliver_student_alerts.run(), 1)
        self.assertEqual([message.to for message in mail.outbox], [[self.student.email], [self.student.email]])
        broken = StudentAlert.objects.get(key="broken:first")
        self.assertEqual((broken.sent_at, broken.attempts, broken.last_error), (None, 1, "OSError"))
        self.assertEqual(deliver_student_alerts.run(), 0)  # Tried again after a few minutes, not at once.
        StudentAlert.objects.filter(pk=broken.pk).update(updated_at=timezone.now() - timedelta(minutes=6))
        self.assertEqual(deliver_student_alerts.run(), 1)

    def refund(self, provider_reference, **changes):
        """Record a refund the way a super admin does."""
        self.client.force_login(get_user_model().objects.get(username="owner"))
        event = PaymentWebhookEvent.objects.get(provider_reference=provider_reference)
        page = self.client.get(reverse("admin:content_paymentwebhookevent_change", args=[event.pk]), secure=True)
        self.assertContains(page, f"?event={event.pk}")
        add = reverse("admin:content_refund_add")
        page = self.client.get(f"{add}?event={event.pk}", secure=True)
        self.assertContains(page, "This page does not send any money")
        form = page.context["adminform"].form
        self.assertEqual(int(form.initial["event"]), event.pk)
        data = {
            "event": event.pk,
            "amount": form.initial["amount"],
            "refunded_on": timezone.localdate().isoformat(),
            "closes_order": "on",
            **changes,
        }
        return self.client.post(add, {k: v for k, v in data.items() if v is not None}, secure=True)

    def test_a_refund_closes_the_order_and_tells_the_student_once(self):
        for kind in KINDS:
            fields = self.checkout(kind)
            self.payfast(fields, payment_id=kind)
            self.emails()
            TutorEarning.objects.filter(source_reference=self.order(kind).reference).update(state="ready")
            self.assertEqual(self.refund(kind).status_code, 302, kind)
            page = self.page(kind)
            self.assertEqual(page["status"], "refunded" if kind == "course" else "cancelled")
            self.assertGreater(Decimal(page["refunded_amount"]), 0)
            self.assertFalse(page.get("payment_failed"))
            subjects = self.emails()
            self.assertEqual(subjects.count("We refunded you | Amaris"), 1)
            # PayFast may repeat its notification, and a second record is refused.
            self.payfast(fields, payment_id=kind)
            self.assertEqual(self.page(kind)["status"], page["status"])
            event = PaymentWebhookEvent.objects.get(provider_reference=kind)
            again = self.client.post(
                reverse("admin:content_refund_add"),
                {"event": event.pk, "amount": "5", "refunded_on": timezone.localdate().isoformat()},
                secure=True,
            )
            self.assertContains(again, "already refunded")
            self.assertEqual(self.emails(), [])
        self.assertEqual(set(Enrollment.objects.values_list("status", flat=True)), {"cancelled"})
        self.assertFalse(TutorEarning.objects.exclude(state="reversed").exists())
        self.assertEqual(self.dashboard().count("We refunded you"), 3)
        orders = self.api.get(reverse("student-orders"), secure=True).json()
        self.assertEqual({order["status_label"] for order in orders}, {"Refunded"})
        self.assertEqual(alert_payfast_payments.run(), 0)
        self.assertEqual(self.emails(), [])

    def test_the_tutor_is_told_that_a_refunded_class_is_cancelled(self):
        self.payfast(self.checkout("live_class"), payment_id="1")
        self.emails()
        self.refund("1")
        self.assertEqual(self.emails(), ["We refunded you | Amaris"])
        told = [message.subject for message in mail.outbox if message.to == ["tutor@example.test"]]
        self.assertEqual(told, ["A class was cancelled | Amaris"])

    def test_refunding_a_second_or_part_payment_keeps_the_order(self):
        for kind in KINDS:
            fields = self.checkout(kind)
            self.payfast(fields, payment_id=f"{kind}-1")
            self.payfast(fields, payment_id=f"{kind}-2")
            status = self.page(kind)["status"]
            self.emails()
            self.refund(f"{kind}-2")
            self.assertEqual(self.emails(), ["We refunded you | Amaris"])
            self.assertIn("Your order is still paid", mail.outbox[0].body)
            self.refund(f"{kind}-1", amount="10.00", closes_order=None)
            self.assertEqual(self.emails(), ["We refunded you | Amaris"])
            self.assertIn("Your order stays open", mail.outbox[0].body)
            self.assertEqual(self.page(kind)["status"], status)
        self.assertEqual(alert_payfast_payments.run(), 0)

    def test_refunding_money_that_came_too_late_ends_the_check(self):
        long_ago = timezone.now() - timedelta(days=30)
        fields = {kind: self.checkout(kind) for kind in KINDS}
        Payment.objects.update(created_at=long_ago)
        LiveClassBooking.objects.update(hold_expires_at=long_ago)
        VideoRequest.objects.update(payment_expires_at=long_ago)
        expire_live_class_holds.run()
        expire_unpaid_video_requests.run()
        for kind in KINDS:
            self.payfast(fields[kind], payment_id=kind)
            self.emails()
            self.refund(kind)
            self.assertEqual(self.emails(), ["We refunded you | Amaris"])
            self.assertIn("This order is closed", mail.outbox[0].body)
            page = self.page(kind)
            self.assertEqual(page["status"], "cancelled")
            self.assertFalse(page.get("needs_review"))
            self.assertIsNotNone(page["refunded_amount"])

    def test_a_refund_must_match_a_real_payment(self):
        self.payfast(self.checkout("course"), payment_id="1")
        self.emails()
        tomorrow = (timezone.localdate() + timedelta(days=1)).isoformat()
        for changes, error in (
            ({"amount": "950.01"}, "cannot be more than that"),
            ({"amount": "0"}, "above zero"),
            ({"refunded_on": tomorrow}, "in PayFast first"),
        ):
            self.assertContains(self.refund("1", **changes), error)
        self.assertEqual((self.page("course")["status"], self.emails()), ("paid", []))
        staff = get_user_model().objects.create_user(username="staff", password=None, is_staff=True)
        self.client.force_login(staff)
        self.assertEqual(self.client.get(reverse("admin:content_refund_add"), secure=True).status_code, 403)
