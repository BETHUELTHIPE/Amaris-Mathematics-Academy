from uuid import UUID

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from content.models import Course, CourseCategory, Payment, StudentRecord, VideoRequest


class AdminListPerformanceTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        users = get_user_model().objects
        cls.viewer = users.create_user(username="performance_readonly", is_staff=True)
        cls.viewer.user_permissions.add(
            *Permission.objects.filter(
                content_type__app_label="content", codename__in=("view_videorequest", "view_payment")
            )
        )
        cls.no_permission = users.create_user(username="performance_no_access", is_staff=True)
        student = StudentRecord.objects.create(
            supabase_user_id=UUID(int=901),
            email="video-admin-performance@example.test",
            first_name="Synthetic",
            last_name="Student",
        )
        cls.tutor_ids = []
        for i in range(15):
            tutor = users.create_user(username=f"performance_tutor_{i:02}") if i < 12 else None
            if tutor:
                cls.tutor_ids.append(tutor.id)
            VideoRequest.objects.create(
                student=student,
                assigned_tutor=tutor,
                reference=f"QA-PERF-VR-{i:02}",
                idempotency_key=f"qa-perf-vr-{i:02}",
                programme="caps",
                subject="mathematics",
                level="Grade 12",
                topic="Synthetic video request",
                request_type=VideoRequest.RequestType.CHAPTER_TOPIC,
                amount="450.00",
                status=VideoRequest.Status.PENDING_PAYMENT if i < 14 else VideoRequest.Status.CANCELLED,
                video_external_id="private-object-not-listable",
            )
        category = CourseCategory.objects.create(name="Synthetic admin benchmark", slug="performance")
        course = Course.objects.create(
            category=category, title="Synthetic algebra", slug="performance-algebra", price="950.00"
        )
        for i in range(16):
            Payment.objects.create(
                reference=f"QA-PERF-PP-{i:02}",
                student=student,
                course=course,
                provider=Payment.Provider.PAYFAST,
                amount="950.00",
                status=Payment.Status.PAID if i < 13 else Payment.Status.PENDING,
                raw_response={"qa_field": "private-provider-payload-not-listable"},
            )

    def setUp(self):
        self.client.force_login(self.viewer)

    def test_filtered_video_list_joins_nullable_tutors_and_skips_global_count(self):
        url = reverse("admin:content_videorequest_changelist")
        with CaptureQueriesContext(connection) as captured:
            response = self.client.get(url, {"status__exact": VideoRequest.Status.PENDING_PAYMENT}, secure=True)
        change_list = response.context["cl"]
        tutor_queries = sum(
            any(f'FROM "auth_user" WHERE "auth_user"."id" = {pk} ' in row["sql"] for pk in self.tutor_ids)
            for row in captured.captured_queries
        )
        print(f"video admin: {len(captured)} SQL queries, {tutor_queries} standalone tutor lookups")
        self.assertContains(response, "performance_tutor_00")
        self.assertEqual({row.reference for row in change_list.result_list}, {f"QA-PERF-VR-{i:02}" for i in range(14)})
        self.assertNotContains(response, "private-object-not-listable")
        self.assertEqual(change_list.result_count, 14)
        self.assertEqual(tutor_queries, 0)
        self.assertIsNone(change_list.full_result_count)

    def test_filtered_payment_list_avoids_unfiltered_count_and_keeps_billing_controls(self):
        url = reverse("admin:content_payment_changelist")
        with CaptureQueriesContext(connection) as captured:
            response = self.client.get(url, {"status__exact": Payment.Status.PAID}, secure=True)
        payment_counts = [
            row["sql"]
            for row in captured.captured_queries
            if "SELECT COUNT(" in row["sql"] and 'FROM "content_payment"' in row["sql"]
        ]
        print(f"payment admin: {len(captured)} SQL queries, {len(payment_counts)} payment counts")
        change_list = response.context["cl"]
        self.assertContains(response, "QA-PERF-PP-12")
        self.assertNotContains(response, "QA-PERF-PP-13")
        self.assertNotContains(response, "private-provider-payload-not-listable")
        self.assertEqual(change_list.result_count, 13)
        self.assertEqual(len(payment_counts), 1)
        self.assertIsNone(change_list.full_result_count)

    def test_staff_without_model_permission_cannot_read_either_list(self):
        self.client.force_login(self.no_permission)
        for model in ("videorequest", "payment"):
            with self.subTest(model=model):
                self.assertEqual(
                    self.client.get(reverse(f"admin:content_{model}_changelist"), secure=True).status_code, 403
                )
