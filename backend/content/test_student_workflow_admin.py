import uuid
from datetime import timedelta

from django.contrib.auth import get_user_model
from django.db import connection
from django.test import TestCase, override_settings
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

    def test_student_filter_applies_to_all_streams_and_live_polls(self):
        self.client.force_login(self.admin)
        other = StudentRecord.objects.create(
            supabase_user_id=uuid.uuid4(), email="unrelated@example.test", first_name="Unrelated", last_name="Learner"
        )
        Enrollment.objects.create(student=other, course=self.course, status="pending")
        home = reverse("admin:amaris_student_workflows")
        details = reverse("admin:amaris_student_workflow_detail", args=["course-progress"])
        response = self.client.get(home, {"student": self.student.pk}, secure=True)
        self.assertContains(response, "Showing workflows for profile")
        self.assertContains(response, "BOOK-DEMO")
        self.assertContains(response, "INV-DEMO")
        self.assertContains(response, "Course payment notifications")
        self.assertNotContains(response, "Unrelated Learner")
        self.assertNotContains(response, "Fixture worksheet")
        self.assertContains(response, f"{details}?student={self.student.pk}")
        self.assertContains(response, f'data-poll-url="?fragment=1&amp;student={self.student.pk}"')
        frag = self.client.get(details, {"student": self.student.pk, "fragment": "1"}, secure=True)
        self.assertContains(frag, "Demo Learner")
        self.assertNotContains(frag, "Unrelated Learner")
        self.assertIn("no-store", frag["Cache-Control"])
        self.assertEqual(frag["X-Amaris-Workflow-Fragment"], "1")

    def test_invalid_filter_and_academy_wide_tracker_are_not_silently_unfiltered(self):
        self.client.force_login(self.admin)
        home = reverse("admin:amaris_student_workflows")
        for value in ("-1", "unknown", "9223372036854775808", "1.0"):
            with self.subTest(value=value):
                self.assertEqual(
                    self.client.get(home, {"student": value, "fragment": "1"}, secure=True).status_code, 400
                )
        library = reverse("admin:amaris_student_workflow_detail", args=["library"])
        self.assertEqual(self.client.get(library, {"student": self.student.pk}, secure=True).status_code, 404)

    @override_settings(AIRFLOW_UI_ENABLED=True, AIRFLOW_UI_URL="https://ops.example.test/airflow/")
    def test_dashboard_and_airflow_link_are_gated_by_django_superuser(self):
        home = reverse("admin:amaris_student_workflows")
        self.assertEqual(self.client.get(home, secure=True).status_code, 302)
        self.client.force_login(self.staff)
        self.assertNotContains(self.client.get(home, secure=True), "Open Airflow UI", status_code=403)
        self.client.force_login(self.admin)
        response = self.client.get(home, secure=True)
        self.assertContains(response, "Open Airflow UI")
        self.assertContains(response, 'href="https://ops.example.test/airflow/"')
        self.assertContains(response, 'rel="noopener noreferrer"')
        self.assertNotContains(response, "<iframe")
        with override_settings(AIRFLOW_UI_ENABLED=False):
            response = self.client.get(home, secure=True)
            self.assertContains(response, "Airflow UI is not connected")
            self.assertNotContains(response, "https://ops.example.test/airflow/")

    def test_numbered_stages_distinguish_verified_payment_from_waiting(self):
        self.client.force_login(self.admin)
        url = reverse("admin:amaris_student_workflow_detail", args=["course-orders"])
        first = self.client.get(url, secure=True)
        stages = first.context["sections"][0]["rows"][0]["steps"]
        self.assertEqual([step.state for step in stages], ["done", "waiting", "done"])
        self.assertContains(first, "STEP 1")
        self.assertContains(first, "STEP 2")
        self.assertContains(first, "STEP 3")
        Payment.objects.filter(pk=self.payment.pk).update(gateway_verified_at=timezone.now())
        after = self.client.get(url, {"fragment": 1}, secure=True)
        self.assertEqual(after.context["sections"][0]["rows"][0]["steps"][1].state, "done")

    def test_airflow_snapshot_samples_all_streams_but_never_exports_student_details(self):
        import json
        from io import StringIO
        from pathlib import Path
        from tempfile import TemporaryDirectory

        from django.core.management import CommandError, call_command

        from ops.shared_airflow.workflow_catalog import CATALOG

        with TemporaryDirectory() as directory:
            call_command("export_workflow_snapshot", directory=directory, stdout=StringIO())
            (path,) = Path(directory).glob("snapshot-*.json")
            payload = path.read_text()
            data = json.loads(payload)["workflows"]
            for role, streams in CATALOG.items():
                self.assertEqual(set(data[role]), set(streams))
            self.assertEqual(data["student"]["course-orders"]["stages"][1]["waiting"], 1)
            for private in ("Demo", "Learner", "COURSE-DEMO", "hidden-student@example.test", "invoice-key"):
                self.assertNotIn(private, payload)
            with self.assertRaises(CommandError):
                call_command("export_workflow_snapshot", directory=directory, stdout=StringIO())
