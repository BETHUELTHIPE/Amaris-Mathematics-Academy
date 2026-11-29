from datetime import timedelta
from decimal import Decimal
from unittest import mock

from django.contrib.admin.helpers import ACTION_CHECKBOX_NAME
from django.contrib.admin.models import LogEntry
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group, Permission
from django.core.cache import caches
from django.core.files.base import ContentFile
from django.core.files.storage import InMemoryStorage
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from content.models import Course, CourseCategory, LiveClassBooking, Page, Payment, StudentRecord, TutorAvailabilitySlot
from content.payment_models import Invoice, NotificationOutbox
from content.services import paystack
from content.services.invoices import invoice_storage_path, student_invoice_key
from content.tasks import publish_scheduled_content


class AcademyStaffAdminTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        users = get_user_model().objects
        cls.publisher = users.create_user(username="publisher", is_staff=True)
        cls.publisher.groups.add(Group.objects.get(name="Academy Content Publishers"))
        cls.reviewer = users.create_user(username="billing", is_staff=True)
        cls.reviewer.groups.add(Group.objects.get(name="Academy Booking and Billing Reviewers"))
        cls.observer = users.create_user(username="observer", is_staff=True)
        cls.observer.user_permissions.add(
            Permission.objects.get(content_type__app_label="content", codename="view_liveclassbooking")
        )
        cls.student_user = users.create_user(username="student")
        cls.student_user.groups.add(Group.objects.get(name="Academy Booking and Billing Reviewers"))
        cls.student = StudentRecord.objects.create(
            supabase_user_id="00000000-0000-4000-8000-000000000010",
            email="student@example.test",
            first_name="Synthetic",
            last_name="Student",
        )
        now = timezone.now()
        start = (now + timedelta(days=2)).replace(second=0, microsecond=0)
        cls.slot = TutorAvailabilitySlot.objects.create(
            tutor=users.create_user(username="tutor", email="tutor@example.test"),
            programme=TutorAvailabilitySlot.Programme.CAPS,
            subject=TutorAvailabilitySlot.Subject.MATHEMATICS,
            level="Grade 12",
            starts_at=start,
            ends_at=start + timedelta(hours=1),
            zoom_join_url="https://zoom.example.test/j/synthetic",
        )
        cls.booking = LiveClassBooking.objects.create(
            reference=paystack.booking_reference("synthetic-admin-recheck"),
            idempotency_key="synthetic-admin-recheck",
            student=cls.student,
            slot=cls.slot,
            programme=cls.slot.programme,
            subject=cls.slot.subject,
            level=cls.slot.level,
            topic="Algebra",
            amount=Decimal("250.00"),
            payment_provider=LiveClassBooking.PaymentProvider.PAYSTACK,
            paystack_mode="test",
        )
        cls.category = CourseCategory.objects.create(name="Synthetic courses", slug="synthetic-courses")
        cls.course = Course.objects.create(category=cls.category, title="Algebra", slug="algebra", price="950.00")
        cls.page = Page.objects.create(title="Synthetic page", slug="synthetic")
        cls.payment = Payment.objects.create(
            reference="PF-SYNTHETIC",
            student=cls.student,
            course=cls.course,
            provider=Payment.Provider.PAYFAST,
            amount="950.00",
            status=Payment.Status.PAID,
            paid_at=now,
            gateway_verified_at=now,
            raw_response={"provider_metadata": "SYNTHETIC-NONDELEGATED"},
        )
        cls.invoice = Invoice.objects.create(
            payment=cls.payment,
            student=cls.student,
            course=cls.course,
            invoice_number="INV-SYNTHETIC",
            amount="950.00",
            issued_at=now,
        )

    def action(self, model, name, pk):
        return self.client.post(
            reverse(f"admin:content_{model}_changelist"),
            {"action": name, "index": "0", ACTION_CHECKBOX_NAME: str(pk)},
            secure=True,
        )

    def test_publisher_can_publish_and_unpublish_but_cannot_view_billing(self):
        self.client.force_login(self.publisher)
        public_cache = caches["public_content"]
        public_cache.set("staff-publication-test", "old")
        with self.captureOnCommitCallbacks(execute=True):
            response = self.action("page", "publish_selected", self.page.pk)
        self.assertEqual(response.status_code, 302)
        self.page.refresh_from_db()
        self.assertTrue(self.page.is_published)
        self.assertIsNone(public_cache.get("staff-publication-test"))

        self.assertEqual(self.action("page", "unpublish_selected", self.page.pk).status_code, 302)
        publish_scheduled_content.run()
        self.page.refresh_from_db()
        self.assertFalse(self.page.is_published)
        self.assertIsNone(self.page.publish_at)
        self.assertEqual(self.client.get(reverse("admin:content_invoice_changelist"), secure=True).status_code, 403)
        self.assertEqual(self.client.get(reverse("admin:content_sitesettings_add"), secure=True).status_code, 403)

    def test_paystack_recheck_uses_gateway_result_and_preserves_idempotency(self):
        self.client.force_login(self.reviewer)
        with mock.patch.dict("os.environ", {"PAYSTACK_MODE": "test"}):
            with mock.patch.object(paystack, "verified_payment", return_value=(100, "1234")) as gateway:
                self.assertEqual(
                    self.action("liveclassbooking", "verify_paystack_payment", self.booking.pk).status_code, 302
                )
            gateway.assert_called_once_with(self.booking.reference)
            self.booking.refresh_from_db()
            self.assertIsNone(self.booking.gateway_verified_at)
            self.assertEqual(self.booking.status, LiveClassBooking.Status.PENDING_PAYMENT)

            with mock.patch.object(paystack, "verified_payment", return_value=(25000, "1234")) as gateway:
                for _ in range(2):
                    self.assertEqual(
                        self.action("liveclassbooking", "verify_paystack_payment", self.booking.pk).status_code, 302
                    )
            gateway.assert_called_once_with(self.booking.reference)

        self.booking.refresh_from_db()
        self.assertEqual(self.booking.status, LiveClassBooking.Status.CONFIRMED)
        self.assertIsNotNone(self.booking.gateway_verified_at)
        self.assertIsNotNone(self.booking.invoice_number)
        self.assertEqual(LogEntry.objects.filter(user=self.reviewer, object_id=str(self.booking.pk)).count(), 1)

    @mock.patch.object(paystack, "verified_payment")
    def test_view_only_staff_cannot_recheck_or_use_forged_booking_changes(self, gateway):
        self.client.force_login(self.observer)
        self.action("liveclassbooking", "verify_paystack_payment", self.booking.pk)
        gateway.assert_not_called()
        self.client.force_login(self.reviewer)
        response = self.client.post(
            reverse("admin:content_liveclassbooking_change", args=(self.booking.pk,)),
            {"status": LiveClassBooking.Status.CONFIRMED, "provider_reference": "FAKE"},
            secure=True,
        )
        self.assertEqual(response.status_code, 403)
        self.booking.refresh_from_db()
        self.assertEqual(self.booking.status, LiveClassBooking.Status.PENDING_PAYMENT)
        self.assertEqual(self.booking.provider_reference, "")

    def test_private_invoice_download_requires_staff_permission_and_verified_payment(self):
        self.client.force_login(self.reviewer)
        storage = InMemoryStorage()
        pdf = b"%PDF-1.7 synthetic invoice"
        storage.save(invoice_storage_path(self.invoice), ContentFile(pdf))
        course_url = reverse("admin:content_invoice_archived_invoice", args=(self.invoice.pk,))
        booking_url = reverse("admin:content_liveclassbooking_archived_invoice", args=(self.booking.pk,))
        with mock.patch("content.admin_invoices.storages", {"student_private": storage}):
            self.assertEqual(self.client.get(booking_url, secure=True).status_code, 404)
            now = timezone.now()
            LiveClassBooking.objects.filter(pk=self.booking.pk).update(
                status=LiveClassBooking.Status.COMPLETED,
                invoice_number="INV-SYNTHETIC-BOOKING",
                paid_at=now,
                gateway_verified_at=now,
            )
            self.assertEqual(self.client.get(booking_url, secure=True).status_code, 404)
            storage.save(student_invoice_key(self.student.supabase_user_id, "INV-SYNTHETIC-BOOKING"), ContentFile(pdf))
            for url in (course_url, booking_url):
                response = self.client.get(url, secure=True)
                self.assertEqual(response.status_code, 200)
                self.assertTrue({"private", "no-store"}.issubset(response["Cache-Control"].split(", ")))
                self.assertEqual(response["Content-Type"], "application/pdf")
                self.assertTrue(response["Content-Disposition"].startswith("attachment;"))
                self.assertEqual(b"".join(response.streaming_content), pdf)

            self.client.force_login(self.publisher)
            self.assertEqual(self.client.get(course_url, secure=True).status_code, 403)
            self.client.force_login(self.student_user)
            self.assertEqual(self.client.get(course_url, secure=True).status_code, 302)

    def test_billing_reviewer_can_find_booking_email_and_see_course_outbox_status(self):
        self.client.force_login(self.reviewer)
        now = timezone.now()
        LiveClassBooking.objects.filter(pk=self.booking.pk).update(
            status=LiveClassBooking.Status.CONFIRMED,
            paid_at=now,
            gateway_verified_at=now,
            confirmation_sent_at=now,
            admin_confirmation_sent_at=now,
        )
        url = reverse("admin:content_liveclassbooking_changelist")
        pending = self.client.get(url, {"confirmations": "pending"}, secure=True)
        self.assertContains(pending, self.booking.reference)
        LiveClassBooking.objects.filter(pk=self.booking.pk).update(tutor_confirmation_sent_at=now)
        accepted = self.client.get(url, {"confirmations": "accepted"}, secure=True)
        self.assertContains(accepted, self.booking.reference)

        outbox = NotificationOutbox.objects.create(
            payment=self.payment,
            destination=self.student.email,
            status=NotificationOutbox.Status.SENT,
            payload={"private_metadata": "SYNTHETIC-NONDELEGATED"},
        )
        detail = self.client.get(reverse("admin:content_notificationoutbox_change", args=(outbox.pk,)), secure=True)
        self.assertContains(detail, "Accepted by email backend at")
        self.assertNotContains(detail, "SYNTHETIC-NONDELEGATED")
        payment = self.client.get(reverse("admin:content_payment_change", args=(self.payment.pk,)), secure=True)
        self.assertContains(payment, self.payment.reference)
        self.assertNotContains(payment, "SYNTHETIC-NONDELEGATED")
