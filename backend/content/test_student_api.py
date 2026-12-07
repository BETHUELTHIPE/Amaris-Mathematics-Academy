from __future__ import annotations

import os
import uuid
from datetime import timedelta
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import patch

from django.test import override_settings
from django.urls import reverse
from django.utils import timezone
from rest_framework.exceptions import AuthenticationFailed
from rest_framework.test import APIRequestFactory, APITestCase

from content.authentication import SupabaseStudentAuthentication, SupabaseStudentPrincipal
from content.models import Course, CourseCategory, CourseModule, Enrollment, Lesson, Payment, StudentRecord
from content.payment_models import Invoice, NotificationOutbox, ServiceTicket


class AcceptanceIdentityTests(APITestCase):
    @override_settings(ACCEPTANCE_GITHUB_OIDC_ENABLED=True)
    def test_distinct_virtual_students_can_seed_checkout_and_poll_only_their_payment(self):
        claims = {
            "repository": "BETHUELTHIPE/Amaris-Mathematics-Academy",
            "event_name": "push",
            "environment": "staging",
            "ref": "refs/heads/main",
            "run_id": "36052676350",
        }
        identities = [
            "00000000-0000-4000-8000-000000000001",
            "00000000-0000-4000-8000-000000000002",
        ]
        references = []
        with (
            patch(
                "content.authentication._GITHUB_JWK_CLIENT.get_signing_key_from_jwt",
                return_value=SimpleNamespace(key="mock-key"),
            ),
            patch("content.authentication.decode_jwt", return_value=claims),
        ):
            for identity in identities:
                headers = {
                    "HTTP_AUTHORIZATION": "Bearer synthetic-test-token",
                    "HTTP_X_AMARIS_ACCEPTANCE": "github-actions",
                    "HTTP_X_AMARIS_ACCEPTANCE_STUDENT": identity,
                }
                seed = self.client.post(reverse("student-acceptance-seed"), {}, format="json", secure=True, **headers)
                self.assertEqual(seed.status_code, 200)
                checkout = self.client.post(
                    reverse("student-checkout"),
                    {
                        "course_slug": seed.data["course_slug"],
                        "idempotency_key": f"capacity-{identity.replace('-', '')}",
                    },
                    format="json",
                    secure=True,
                    **headers,
                )
                self.assertEqual(checkout.status_code, 201)
                reference = checkout.data["payment_reference"]
                references.append(reference)
                own = self.client.get(reverse("student-payment-status", args=[reference]), secure=True, **headers)
                self.assertEqual(own.status_code, 200)
                self.assertEqual(own.data["status"], "pending")
            other_student_headers = {
                "HTTP_AUTHORIZATION": "Bearer synthetic-test-token",
                "HTTP_X_AMARIS_ACCEPTANCE": "github-actions",
                "HTTP_X_AMARIS_ACCEPTANCE_STUDENT": identities[0],
            }
            cross_user = self.client.get(
                reverse("student-payment-status", args=[references[1]]),
                secure=True,
                **other_student_headers,
            )
            self.assertEqual(cross_user.status_code, 404)

    @override_settings(ACCEPTANCE_GITHUB_OIDC_ENABLED=True)
    def test_signed_run_has_isolated_synthetic_students_without_repeated_writes(self):
        claims = {
            "repository": "BETHUELTHIPE/Amaris-Mathematics-Academy",
            "event_name": "push",
            "environment": "staging",
            "ref": "refs/heads/main",
            "run_id": "36052676350",
        }
        factory = APIRequestFactory()
        authenticator = SupabaseStudentAuthentication()

        def principal(identifier):
            request = factory.get(
                "/api/v1/student/courses/",
                HTTP_AUTHORIZATION="Bearer synthetic-test-token",
                HTTP_X_AMARIS_ACCEPTANCE="github-actions",
                HTTP_X_AMARIS_ACCEPTANCE_STUDENT=identifier,
            )
            return authenticator.authenticate(request)[0]

        with (
            patch(
                "content.authentication._GITHUB_JWK_CLIENT.get_signing_key_from_jwt",
                return_value=SimpleNamespace(key="mock-key"),
            ),
            patch("content.authentication.decode_jwt", return_value=claims),
        ):
            first = principal("00000000-0000-4000-8000-000000000001")
            first_updated_at = first.student.updated_at
            same = principal("00000000-0000-4000-8000-000000000001")
            other = principal("00000000-0000-4000-8000-000000000002")
            first.student.refresh_from_db()

            self.assertEqual(first.pk, same.pk)
            self.assertEqual(first.student.updated_at, first_updated_at)
            self.assertNotEqual(first.pk, other.pk)
            self.assertNotEqual(first.email, other.email)
            self.assertEqual(StudentRecord.objects.count(), 2)

            with self.assertRaises(AuthenticationFailed):
                principal("invalid-student")

    @override_settings(ACCEPTANCE_GITHUB_OIDC_ENABLED=False)
    def test_synthetic_identity_cannot_be_enabled_by_headers_alone(self):
        request = APIRequestFactory().get(
            "/api/v1/student/courses/",
            HTTP_AUTHORIZATION="Bearer synthetic-test-token",
            HTTP_X_AMARIS_ACCEPTANCE="github-actions",
            HTTP_X_AMARIS_ACCEPTANCE_STUDENT="00000000-0000-4000-8000-000000000001",
        )
        with self.assertRaises(AuthenticationFailed):
            SupabaseStudentAuthentication().authenticate(request)


class StudentJourneyApiTests(APITestCase):
    def setUp(self):
        self.student = StudentRecord.objects.create(
            supabase_user_id=uuid.UUID("00000000-0000-4000-8000-000000000201"),
            email="journey.student@example.test",
            first_name="Journey",
            last_name="Student",
        )
        self.other = StudentRecord.objects.create(
            supabase_user_id=uuid.UUID("00000000-0000-4000-8000-000000000202"),
            email="other.journey@example.test",
            first_name="Other",
            last_name="Student",
        )
        category = CourseCategory.objects.create(name="Journey", slug="journey")
        self.course = Course.objects.create(
            category=category,
            title="Journey Mathematics",
            slug="journey-mathematics",
            short_description="Synthetic journey course",
            description="Synthetic journey course used only in automated tests.",
            curriculum="Synthetic",
            academic_level="Test",
            price=Decimal("950.00"),
            status=Course.Status.PUBLISHED,
        )
        module = CourseModule.objects.create(course=self.course, title="Module 1", order=1, is_published=True)
        self.lesson = Lesson.objects.create(
            module=module,
            title="Algebra foundations",
            slug="algebra-foundations",
            order=1,
            is_published=True,
        )
        self.enrollment = Enrollment.objects.create(
            student=self.student,
            course=self.course,
            status=Enrollment.Status.ACTIVE,
        )

    def authenticate(self, student=None):
        student = student or self.student
        self.client.force_authenticate(
            user=SupabaseStudentPrincipal(
                student=student,
                supabase_user_id=str(student.supabase_user_id),
                email=student.email,
            )
        )

    def test_dashboard_first_lesson_is_published_ordered_and_student_scoped(self):
        self.authenticate()
        module = self.lesson.module
        Lesson.objects.create(
            module=module,
            title="Draft",
            slug="draft",
            order=0,
            is_published=False,
        )
        self.lesson.publish_at = timezone.now() + timedelta(days=1)
        self.lesson.save(update_fields=["publish_at"])
        available = Lesson.objects.create(
            module=module,
            title="Available lesson",
            slug="available",
            order=2,
            is_published=True,
        )
        hidden_module = CourseModule.objects.create(
            course=self.course,
            title="Hidden module",
            order=0,
            is_published=False,
        )
        Lesson.objects.create(
            module=hidden_module,
            title="Hidden",
            slug="hidden",
            order=0,
            is_published=True,
        )
        response = self.client.get(reverse("student-courses"), secure=True)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data[0]["first_lesson"], {"slug": available.slug, "title": available.title})
        self.assertIsNone(response.data[0]["resume"]["last_lesson"])

        self.authenticate(self.other)
        response = self.client.get(reverse("student-courses"), secure=True)
        self.assertEqual(response.data, [])

        self.authenticate()
        available.is_published = False
        available.save(update_fields=["is_published"])
        response = self.client.get(reverse("student-courses"), secure=True)
        self.assertIsNone(response.data[0]["first_lesson"])

    def test_checkout_creation_and_status_polling_use_server_owned_facts(self):
        self.authenticate()
        checkout = self.client.post(
            reverse("student-checkout"),
            {"course_slug": self.course.slug, "idempotency_key": "journey-checkout-001"},
            format="json",
            secure=True,
        )
        self.assertEqual(checkout.status_code, 201)
        self.assertEqual(checkout.data["status"], Payment.Status.PENDING)
        self.assertEqual(checkout.data["fields"]["amount"], "950.00")
        self.assertIn("sandbox.payfast.co.za", checkout.data["gateway_url"])

        reference = checkout.data["payment_reference"]
        status_response = self.client.get(reverse("student-payment-status", args=[reference]), secure=True)
        self.assertEqual(status_response.status_code, 200)
        self.assertEqual(status_response.data["status"], Payment.Status.PENDING)

        self.authenticate(self.other)
        cross_user = self.client.get(reverse("student-payment-status", args=[reference]), secure=True)
        self.assertEqual(cross_user.status_code, 404)

    def test_last_lesson_resume_persists_and_is_student_scoped(self):
        self.authenticate()
        update = self.client.patch(
            reverse("student-progress"),
            {
                "course_slug": self.course.slug,
                "lesson_slug": self.lesson.slug,
                "position_seconds": 347,
                "progress_percent": 42,
            },
            format="json",
            secure=True,
        )
        self.assertEqual(update.status_code, 200)
        self.assertEqual(update.data["last_lesson"]["slug"], self.lesson.slug)
        self.assertEqual(update.data["last_position_seconds"], 347)
        self.assertEqual(update.data["progress_percent"], 42)

        resumed = self.client.get(reverse("student-resume", args=[self.course.slug]), secure=True)
        self.assertEqual(resumed.status_code, 200)
        self.assertEqual(resumed.data["last_lesson"]["slug"], self.lesson.slug)
        self.assertEqual(resumed.data["last_position_seconds"], 347)

        self.authenticate(self.other)
        cross_user = self.client.get(reverse("student-resume", args=[self.course.slug]), secure=True)
        self.assertEqual(cross_user.status_code, 404)

    def test_acceptance_payment_completion_uses_real_fulfillment_path_in_sandbox(self):
        self.course.slug = "acceptance-capacity-mathematics"
        self.course.save(update_fields=["slug", "updated_at"])
        principal = SupabaseStudentPrincipal(
            student=self.student,
            supabase_user_id=str(self.student.supabase_user_id),
            email=self.student.email,
        )
        self.client.force_authenticate(
            user=principal,
            token={"provider": "github-actions-oidc"},
        )

        with patch.dict(os.environ, {"PAYFAST_MODE": "sandbox"}):
            checkout = self.client.post(
                reverse("student-checkout"),
                {
                    "course_slug": self.course.slug,
                    "idempotency_key": "acceptance-paid-001",
                },
                format="json",
                secure=True,
            )
            self.assertEqual(checkout.status_code, 201)
            reference = checkout.data["payment_reference"]
            completed = self.client.post(
                reverse("student-acceptance-payment-complete", args=[reference]),
                {},
                format="json",
                secure=True,
            )

        self.assertEqual(completed.status_code, 200)
        self.assertEqual(completed.data["status"], Payment.Status.PAID)
        self.assertEqual(completed.data["enrollment_status"], Enrollment.Status.ACTIVE)
        payment = Payment.objects.get(reference=reference)
        self.assertEqual(payment.status, Payment.Status.PAID)
        self.assertIsNotNone(payment.gateway_verified_at)
        self.assertTrue(Invoice.objects.filter(payment=payment).exists())
        self.assertTrue(ServiceTicket.objects.filter(payment=payment).exists())
        self.assertTrue(NotificationOutbox.objects.filter(payment=payment).exists())

    def test_acceptance_payment_completion_is_disabled_in_live_payfast_mode(self):
        self.course.slug = "acceptance-capacity-mathematics"
        self.course.save(update_fields=["slug", "updated_at"])
        principal = SupabaseStudentPrincipal(
            student=self.student,
            supabase_user_id=str(self.student.supabase_user_id),
            email=self.student.email,
        )
        self.client.force_authenticate(
            user=principal,
            token={"provider": "github-actions-oidc"},
        )

        with patch.dict(os.environ, {"PAYFAST_MODE": "sandbox"}):
            checkout = self.client.post(
                reverse("student-checkout"),
                {
                    "course_slug": self.course.slug,
                    "idempotency_key": "acceptance-live-001",
                },
                format="json",
                secure=True,
            )
        reference = checkout.data["payment_reference"]

        with patch.dict(os.environ, {"PAYFAST_MODE": "live"}):
            completed = self.client.post(
                reverse("student-acceptance-payment-complete", args=[reference]),
                {},
                format="json",
                secure=True,
            )

        self.assertEqual(completed.status_code, 403)
        self.assertEqual(Payment.objects.get(reference=reference).status, Payment.Status.PENDING)

    def test_anonymous_student_journey_is_rejected(self):
        self.client.force_authenticate(user=None)
        response = self.client.post(
            reverse("student-checkout"),
            {"course_slug": self.course.slug, "idempotency_key": "anonymous-checkout"},
            format="json",
            secure=True,
        )
        self.assertEqual(response.status_code, 401)
