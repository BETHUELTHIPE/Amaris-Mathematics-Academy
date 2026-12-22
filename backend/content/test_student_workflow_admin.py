import uuid
from datetime import timedelta

from django.contrib.auth import get_user_model
from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from .library_models import LibraryResource
from .models import (
    Course,
    CourseCategory,
    Enrollment,
    LiveClassBooking,
    Payment,
    StudentRecord,
    TutorAvailabilitySlot,
    VideoRequest,
)
from .payment_models import Invoice, NotificationOutbox
from .tutor_academic_models import TutorAcademicRecord


class StudentWorkflowAdminTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.admin = get_user_model().objects.create_superuser("fixture-superuser")
        cls.staff = get_user_model().objects.create_user("fixture-staff", is_staff=True)
        cls.student = StudentRecord.objects.create(
            supabase_user_id=uuid.uuid4(),
            email="hidden-student@example.test",
            first_name="Demo",
            last_name="Learner",
        )
        cls.course = Course.objects.create(
            category=CourseCategory.objects.create(name="CAPS", slug="caps"),
            title="Fixture calculus",
            slug="fixture-calculus",
            price=100,
        )
        cls.enrollment = Enrollment.objects.create(student=cls.student, course=cls.course, status="active")
        cls.payment = Payment.objects.create(
            reference="COURSE-DEMO",
            student=cls.student,
            course=cls.course,
            enrollment=cls.enrollment,
            provider="payfast",
            status="paid",
            amount=100,
            raw_response={"private": "raw-payment-do-not-render"},
        )
        Invoice.objects.create(
            payment=cls.payment,
            student=cls.student,
            course=cls.course,
            amount=100,
            issued_at=timezone.now(),
            invoice_number="INV-DEMO",
            pdf_storage_path="invoice-key-do-not-render",
        )
        NotificationOutbox.objects.create(
            payment=cls.payment, destination="hidden-recipient@example.test", status="queued"
        )
        start = timezone.now() + timedelta(days=1)
        slot = TutorAvailabilitySlot.objects.create(
            tutor=cls.staff,
            programme="caps",
            subject="mathematics",
            level="Grade 12",
            starts_at=start,
            ends_at=start + timedelta(hours=1),
        )
        cls.booking = LiveClassBooking.objects.create(
            reference="BOOK-DEMO",
            idempotency_key="booking-fixture",
            student=cls.student,
            slot=slot,
            programme="caps",
            subject="mathematics",
            level="Grade 12",
            topic="Fixture",
        )
        TutorAcademicRecord.objects.create(
            booking=cls.booking,
            recorded_by=cls.staff,
            attendance="attended",
            homework="submitted",
            zoom_joined_at=timezone.now(),
            homework_submitted_at=timezone.now(),
            homework_file="homework-key-do-not-render",
        )
        VideoRequest.objects.create(
            reference="VIDEO-DEMO",
            idempotency_key="video-fixture",
            student=cls.student,
            amount=450,
            programme="caps",
            subject="mathematics",
            level="Grade 12",
            topic="Fixture",
            request_type="chapter_topic",
            status="ready",
            video_provider="direct",
            video_external_id="video-key-do-not-render",
        )
        LibraryResource.objects.create(
            title="Fixture worksheet",
            resource_type="worksheet",
            sharing_permitted=True,
            file="library-key-do-not-render",
            size_bytes=1,
            is_published=True,
        )

    def test_overview_covers_all_recorded_streams_without_private_details(self):
        self.client.force_login(self.admin)
        response = self.client.get(reverse("admin:amaris_student_workflows"), secure=True)
        for expected in (
            "Student profiles",
            "BOOK-DEMO",
            "COURSE-DEMO",
            "Fixture calculus",
            "VIDEO-DEMO",
            "INV-DEMO",
            "Course payment notifications",
            "Zoom join recorded",
            "Submitted",
            "Fixture worksheet",
            "Paid course access not enabled",
            "Playback not enabled",
            "No backup recorded",
        ):
            self.assertContains(response, expected)
        for private in ("-do-not-render", "hidden-student@example.test", "hidden-recipient@example.test"):
            self.assertNotContains(response, private)
        self.assertContains(self.client.get(reverse("admin:index"), secure=True), "Student workflow trackers")

    def test_fragment_reads_latest_state_and_does_not_change_records(self):
        self.client.force_login(self.admin)
        url = reverse("admin:amaris_student_workflows")
        with CaptureQueriesContext(connection) as capture:
            first = self.client.get(url, {"fragment": 1}, secure=True)
        self.assertEqual(len(capture), 11)  # nine bounded stream reads and two session/user reads
        self.assertFalse(any(query["sql"].lstrip().split()[0].upper() != "SELECT" for query in capture))
        self.assertEqual(first["X-Amaris-Workflow-Fragment"], "1")
        self.assertIn("no-store", first["Cache-Control"])
        self.assertNotContains(first, "Paid course access enabled")
        Payment.objects.filter(pk=self.payment.pk).update(gateway_verified_at=timezone.now())
        LiveClassBooking.objects.filter(pk=self.booking.pk).update(
            status="confirmed", gateway_verified_at=timezone.now()
        )
        after = self.client.get(url, {"fragment": 1}, secure=True)
        self.assertContains(after, "Paid course access enabled")
        self.assertContains(after, "Confirmed")
        self.assertContains(after, "Payment verified")
        self.assertNotContains(after, "data-workflow-toggle")

    def test_anonymous_staff_and_post_cannot_use_trackers(self):
        url = reverse("admin:amaris_student_workflows")
        detail = reverse("admin:amaris_student_workflow_detail", args=["bookings"])
        self.assertEqual(self.client.get(url, {"fragment": 1}, secure=True).status_code, 302)
        self.client.force_login(self.staff)
        for route in (url, detail):
            response = self.client.get(route, {"fragment": 1}, secure=True)
            self.assertNotContains(response, "BOOK-DEMO", status_code=403)
            self.assertNotIn("X-Amaris-Workflow-Fragment", response)
        self.assertNotContains(self.client.get(reverse("admin:index"), secure=True), "Student workflow trackers")
        self.client.force_login(self.admin)
        self.assertEqual(self.client.post(url, secure=True).status_code, 405)
        self.assertEqual(self.client.head(detail, secure=True).status_code, 200)
        unknown = reverse("admin:amaris_student_workflow_detail", args=["unknown"])
        self.assertEqual(self.client.get(unknown, secure=True).status_code, 404)

    def test_overview_preview_and_detail_pagination_are_bounded(self):
        self.client.force_login(self.admin)
        StudentRecord.objects.bulk_create(
            [StudentRecord(supabase_user_id=uuid.uuid4(), email=f"demo-{i}@example.test") for i in range(34)]
        )
        home = self.client.get(reverse("admin:amaris_student_workflows"), secure=True)
        self.assertEqual(len(home.context["sections"][0]["rows"]), 3)
        accounts = reverse("admin:amaris_student_workflow_detail", args=["accounts"])
        first = self.client.get(accounts, secure=True)
        self.assertEqual(len(first.context["sections"][0]["rows"]), 30)
        self.assertContains(first, 'href="?page=2"')
        second = self.client.get(accounts, {"page": 2}, secure=True)
        self.assertEqual(len(second.context["sections"][0]["rows"]), 5)
        self.assertContains(second, 'data-poll-url="?fragment=1&amp;page=2"')
