import os
import uuid
from datetime import UTC, datetime, timedelta
from io import BytesIO
from types import SimpleNamespace
from unittest.mock import Mock, patch

from django.core.files.storage import InMemoryStorage
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from pypdf import PdfReader
from rest_framework.test import APIClient

from content.models import Course, CourseCategory, CourseModule, Enrollment, Lesson, Payment, StudentRecord
from content.services.payments import PaymentSecurityError, _fulfill_verified_payment
from content.services.subscriptions import (
    CURRICULUM_ALIASES,
    add_calendar_months,
    create_subscription_checkout,
    process_subscription_notification,
    active_course_access,
    subscription_invoice,
)
from content.subscription_models import CurriculumSubscription


@override_settings(COURSE_SUBSCRIPTIONS_SANDBOX_ENABLED=True, PUBLIC_SITE_URL="https://academy.example.test")
class SubscriptionTests(TestCase):
    def setUp(self):
        self.env = patch.dict(os.environ, {"PAYFAST_MODE": "sandbox", "PUBLIC_API_URL": "https://api.example.test"})
        self.env.start()
        self.addCleanup(self.env.stop)
        self.student = StudentRecord.objects.create(supabase_user_id=uuid.uuid4(), email="subscription@example.test")
        category = CourseCategory.objects.create(name="Synthetic", slug="synthetic")
        self.course = Course.objects.create(
            category=category,
            title="CAPS maths",
            slug="caps-maths",
            curriculum="CAPS",
            price="950",
            status="published",
            is_published=True,
        )
        module = CourseModule.objects.create(course=self.course, title="Module", is_published=True)
        self.lesson = Lesson.objects.create(module=module, title="Lesson", slug="lesson", is_published=True)
        self.api = APIClient()
        self.api.force_authenticate(
            user=SimpleNamespace(student=self.student, pk=self.student.pk, is_authenticated=True)
        )

    def checkout(self, curriculum="caps", months=4, key="test-test-test"):
        return create_subscription_checkout(
            student=self.student, curriculum=curriculum, months=months, idempotency_key=key
        )

    def payload(self, item, **changes):
        return {
            "merchant_id": "10000100",
            "amount_gross": str(item.amount),
            "pf_payment_id": "test-" + item.reference,
            "m_payment_id": item.reference,
            "payment_status": "COMPLETE",
            "custom_str1": str(self.student.supabase_user_id),
            "custom_str2": f"{item.curriculum}:{item.months}",
            **changes,
        }

    def paid(self):
        item, _, _ = self.checkout()
        result = process_subscription_notification(
            self.payload(item), gateway=Mock(verify_notification=Mock(return_value=True))
        )
        self.assertTrue(result.accepted)
        item.refresh_from_db()
        return item

    def test_all_curricula_same_prices_and_no_access_before_payment(self):
        for curriculum in CURRICULUM_ALIASES:
            for months, price in [(4, "3800.00"), (8, "7600.00")]:
                item, url, fields = self.checkout(curriculum, months, f"key-{curriculum}-{months}")
                self.assertEqual(fields["amount"], price)
                self.assertIn("sandbox.payfast.co.za", url)
                self.assertNotIn("subscription_type", fields)
                self.assertEqual(item.status, "pending")
                self.assertIsNone(item.ends_at)
                item.delete()  # Separate alternative terms; a single pending order is enforced.
        active_course_access(self.student)
        self.assertFalse(Enrollment.objects.exists())

    def test_retries_are_idempotent_and_changed_selection_is_rejected(self):
        first, _, _ = self.checkout()
        self.assertEqual(first.pk, self.checkout()[0].pk)
        self.assertEqual(first.pk, self.checkout(key="another-unique-key")[0].pk)
        with self.assertRaises(PaymentSecurityError):
            self.checkout("ieb")
        self.assertEqual(CurriculumSubscription.objects.count(), 1)

    def test_callback_requires_independent_verification_amount_identity_and_mode(self):
        item, _, _ = self.checkout()
        for changes in (
            {"amount_gross": "1.00"},
            {"amount_gross": "NaN"},
            {"custom_str1": str(uuid.uuid4())},
            {"custom_str2": "ieb:8"},
            {"merchant_id": "wrong"},
        ):
            self.assertFalse(
                process_subscription_notification(
                    self.payload(item, **changes), gateway=Mock(verify_notification=Mock(return_value=True))
                ).accepted
            )
        self.assertFalse(
            process_subscription_notification(
                self.payload(item), gateway=Mock(verify_notification=Mock(return_value=False))
            ).accepted
        )
        with patch.dict(
            os.environ, {"PAYFAST_MODE": "live", "PAYFAST_MERCHANT_ID": "live", "PAYFAST_MERCHANT_KEY": "synthetic"}
        ):
            self.assertFalse(
                process_subscription_notification(
                    self.payload(item), gateway=Mock(verify_notification=Mock(return_value=True))
                ).accepted
            )
        item.refresh_from_db()
        self.assertIsNone(item.starts_at)

    def test_calendar_terms_and_duplicate_callbacks_do_not_extend_access(self):
        january = datetime(2026, 1, 31, tzinfo=UTC)
        self.assertEqual(add_calendar_months(january, 4).date().isoformat(), "2026-05-31")
        self.assertEqual(add_calendar_months(january, 8).date().isoformat(), "2026-09-30")
        item = self.paid()
        end = item.ends_at
        result = process_subscription_notification(
            self.payload(item), gateway=Mock(verify_notification=Mock(return_value=True))
        )
        self.assertTrue(result.duplicate)
        item.refresh_from_db()
        self.assertEqual(item.ends_at, end)

    def test_expiry_refund_and_curriculum_change_remove_subscription_lesson_access(self):
        item = self.paid()
        active_course_access(self.student)
        path = reverse("student-lesson", args=[self.course.slug, self.lesson.slug])
        self.assertEqual(self.api.get(reverse("student-courses"), secure=True).status_code, 200)
        self.assertEqual(self.api.get(path, secure=True).status_code, 200)
        self.assertFalse(Enrollment.objects.exists())  # List and lesson reads do not materialize progress.
        progress = self.api.patch(
            reverse("student-progress"),
            {
                "course_slug": self.course.slug,
                "lesson_slug": self.lesson.slug,
                "position_seconds": 42,
                "progress_percent": 12,
            },
            format="json",
            secure=True,
        )
        self.assertEqual(progress.status_code, 200)
        self.assertTrue(Enrollment.objects.get(student=self.student, course=self.course).subscription_progress)
        self.course.curriculum = "IEB"
        self.course.save()
        self.assertEqual(self.api.get(path, secure=True).status_code, 404)
        self.course.curriculum = "CAPS"
        self.course.save()
        item.ends_at = timezone.now() - timedelta(seconds=1)
        item.save()
        self.assertEqual(self.api.get(path, secure=True).status_code, 404)
        item.ends_at = timezone.now() + timedelta(days=1)
        item.status = "refunded"
        item.save()
        self.assertEqual(self.api.get(path, secure=True).status_code, 404)

    def test_status_private_return_parameters_cannot_activate_and_price_is_server_owned(self):
        for invalid in ({"months": 4}, {"curriculum": "all", "months": 4}, {"curriculum": "caps", "months": 12}):
            response = self.api.post(
                reverse("subscription-checkout"),
                {**invalid, "idempotency_key": "invalid-selection"},
                format="json",
                secure=True,
            )
            self.assertEqual(response.status_code, 400)
        response = self.api.post(
            reverse("subscription-checkout"),
            {"curriculum": "university", "months": 8, "idempotency_key": "private-api-test", "amount": "0.01"},
            format="json",
            secure=True,
        )
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.data["fields"]["amount"], "7600.00")
        reference = response.data["subscription"]["reference"]
        path = reverse("subscription-status", args=[reference])
        status = self.api.get(path + "?status=paid", secure=True)
        self.assertFalse(status.data["active"])
        self.assertEqual(status["Cache-Control"], "private, no-store")
        other = StudentRecord.objects.create(supabase_user_id=uuid.uuid4(), email="other@example.test")
        self.api.force_authenticate(user=SimpleNamespace(student=other, pk=other.pk, is_authenticated=True))
        self.assertEqual(self.api.get(path, secure=True).status_code, 404)
        self.api.force_authenticate(user=None)
        self.assertEqual(self.api.get(path, secure=True).status_code, 401)

    def test_separate_verified_course_purchase_survives_subscription_expiry(self):
        item = self.paid()
        active_course_access(self.student)
        Enrollment.objects.create(
            student=self.student, course=self.course, status=Enrollment.Status.ACTIVE, subscription_progress=True
        )
        payment = Payment.objects.create(
            reference="synthetic-direct-course-purchase",
            student=self.student,
            course=self.course,
            provider="payfast",
            status="paid",
            amount=self.course.price,
            gateway_verified_at=timezone.now(),
            paid_at=timezone.now(),
        )
        with self.captureOnCommitCallbacks(execute=False):
            _fulfill_verified_payment(payment)
        self.assertFalse(Enrollment.objects.get(student=self.student, course=self.course).subscription_progress)
        item.ends_at = timezone.now() - timedelta(seconds=1)
        item.save()
        path = reverse("student-lesson", args=[self.course.slug, self.lesson.slug])
        self.assertEqual(self.api.get(path, secure=True).status_code, 200)

    def test_paid_invoice_uses_existing_pdf_renderer_and_private_storage(self):
        item = self.paid()
        storage = InMemoryStorage()
        with patch("content.services.subscriptions.storages", {"student_private": storage}):
            with subscription_invoice(item) as document:
                data = document.read()
            self.assertTrue(data.startswith(b"%PDF"))
            pages = PdfReader(BytesIO(data)).pages
            self.assertEqual(len(pages), 1)
            invoice_text = " ".join(" ".join(page.extract_text() for page in pages).split())
            self.assertIn("2 x 2-hour one-to-one Zoom sessions per week (4 hours total)", invoice_text)
            self.assertIn("Published courses in the selected curriculum", invoice_text)
            item.refresh_from_db()
            self.assertTrue(item.pdf_storage_path.startswith(str(self.student.supabase_user_id)))
            with subscription_invoice(item) as document:
                self.assertEqual(document.read(), data)

    @override_settings(COURSE_SUBSCRIPTIONS_SANDBOX_ENABLED=False)
    def test_payment_launch_gate_defaults_closed(self):
        with self.assertRaises(PaymentSecurityError):
            self.checkout()

    def test_paid_session_requests_are_owner_only_and_limited_to_two_per_sast_week(self):
        item = self.paid()
        target = reverse("subscription-sessions", args=[item.reference])
        from zoneinfo import ZoneInfo

        local = timezone.now().astimezone(ZoneInfo("Africa/Johannesburg"))
        monday = (local + timedelta(days=7 - local.weekday())).replace(hour=9, minute=0, second=0, microsecond=0)

        def send(value):
            return self.api.post(target, {"preferred_start": value.isoformat()}, format="json", secure=True)

        first = send(monday)
        self.assertEqual(first.status_code, 201, first.data)
        self.assertEqual(first.data["duration_minutes"], 120)
        self.assertEqual(first.data["status"], "requested")
        self.assertEqual(send(monday).status_code, 200)
        self.assertEqual(send(monday + timedelta(hours=1)).status_code, 409)
        self.assertEqual(send(monday + timedelta(days=1)).status_code, 201)
        self.assertEqual(send(monday + timedelta(days=2)).status_code, 409)
        self.assertEqual(send(monday + timedelta(days=7)).status_code, 201)
        self.assertEqual(len(self.api.get(target, secure=True).data), 3)
        other = StudentRecord.objects.create(supabase_user_id=uuid.uuid4(), email="other@example.test")
        self.api.force_authenticate(user=SimpleNamespace(student=other, pk=other.pk, is_authenticated=True))
        self.assertEqual(self.api.get(target, secure=True).status_code, 404)
        self.assertEqual(send(monday).status_code, 404)

    def test_existing_pending_plan_cannot_be_replaced_by_a_different_amount(self):
        first, _, _ = self.checkout()
        with self.assertRaisesMessage(PaymentSecurityError, "different term"):
            self.checkout(months=8, key="different-key-123")
        self.assertEqual(first.pk, self.checkout(key="new-retry-key-123")[0].pk)
        self.assertEqual(CurriculumSubscription.objects.count(), 1)

    def test_live_mode_cannot_create_or_settle_subscriptions_even_with_feature_flag(self):
        item, _, _ = self.checkout()
        with patch.dict(os.environ, {"PAYFAST_MODE": "live"}):
            with self.assertRaisesMessage(PaymentSecurityError, "not available"):
                self.checkout()
            gateway = Mock()
            self.assertFalse(process_subscription_notification(self.payload(item), gateway=gateway).accepted)
            gateway.verify_notification.assert_not_called()

    def test_subscription_uses_normal_itn_dispatcher_and_no_browser_activation(self):
        order, _, _ = self.checkout()
        private = reverse("subscription-status", args=[order.reference])
        untrusted = self.api.get(private + "?status=paid", secure=True)
        self.assertFalse(untrusted.data["active"])
        with patch("content.payfast_views.HttpPayFastVerificationGateway") as gateway:
            gateway.return_value.verify_notification.return_value = True
            callback = APIClient().post(
                reverse("payfast-itn"), self.payload(order), format="json", secure=True,
                REMOTE_ADDR="197.97.145.145",
            )
        self.assertEqual(callback.status_code, 200, callback.data)
        self.assertTrue(self.api.get(private, secure=True).data["active"])

    def test_closed_pending_checkout_allows_new_term_but_late_payment_requires_review(self):
        old, _, _ = self.checkout()
        cancelled_return = reverse("subscription-status", args=[old.reference]) + "?cancelled=1"
        self.assertEqual(self.api.get(cancelled_return, secure=True).data["status"], "pending")
        CurriculumSubscription.objects.filter(pk=old.pk).update(checkout_expires_at=timezone.now() - timedelta(minutes=1))
        replacement, _, _ = self.checkout(months=8, key="replacement-8-month")
        self.assertNotEqual(replacement.pk, old.pk)
        old.refresh_from_db()
        self.assertEqual(old.status, old.Status.EXPIRED)
        payment = process_subscription_notification(self.payload(old), gateway=Mock(verify_notification=Mock(return_value=True)))
        self.assertTrue(payment.accepted)
        old.refresh_from_db()
        self.assertEqual(old.status, old.Status.REVIEW)
        self.assertIsNone(old.starts_at)

    def test_verified_refund_revokes_derived_entitlement_and_replay_cannot_reopen(self):
        item = self.paid()
        path = reverse("student-lesson", args=[self.course.slug, self.lesson.slug])
        self.assertEqual(self.api.get(path, secure=True).status_code, 200)
        gateway = Mock(verify_notification=Mock(return_value=True))
        refund = process_subscription_notification(self.payload(item, payment_status="REFUNDED"), gateway=gateway)
        self.assertTrue(refund.accepted)
        self.assertEqual(self.api.get(path, secure=True).status_code, 404)
        self.assertTrue(process_subscription_notification(self.payload(item), gateway=gateway).duplicate)
        self.assertEqual(self.api.get(path, secure=True).status_code, 404)

    def test_callback_url_matches_existing_deployed_api_prefix_contract(self):
        with patch.dict(os.environ, {"PUBLIC_API_URL": "https://api.example.test/api/v1/"}):
            _, _, fields = self.checkout()
        self.assertEqual(fields["notify_url"], "https://api.example.test/api/v1/payfast/itn/")
