"""Consent, payment, TTL, privacy, rendering and cleanup acceptance with synthetic learners."""

from datetime import timedelta
from io import StringIO
from uuid import uuid4

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.db import connection
from django.test import Client, override_settings
from django.urls import reverse
from django.utils import timezone
from rest_framework.test import APITestCase

from .authentication import SupabaseStudentPrincipal
from .math_activity_models import MathTutorActivity
from .math_tutor_presence_models import MathTutorPresence
from .models import Course, CourseCategory, Enrollment, Payment, StudentRecord


@override_settings(
    AMARIS_MATH_TUTOR_PRESENCE_ENABLED=True,
    AMARIS_MATH_TUTOR_ENABLED=True,
    AMARIS_MATH_TUTOR_API_KEY="fixture-not-a-provider-key",
    STORAGES={
        **settings.STORAGES,
        "staticfiles": {
            "BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage",
        },
    },
)
class MathTutorPresenceTests(APITestCase):
    def setUp(self):
        self.now = timezone.now()
        self.course = Course.objects.create(
            category=CourseCategory.objects.create(name="Presence fixtures", slug="presence-fixtures"),
            title="Presence course",
            slug="presence-course",
            price=100,
        )
        self.learner = self.student()
        self.payment = self.pay(self.learner)
        self.url = reverse("student-math-tutor-presence")
        self.data_url = reverse("admin:ai_tutor_live_data")
        self.admin_url = reverse("admin:ai_tutor_live")
        self.ordinary_staff = get_user_model().objects.create_user(username="presence-limited", is_staff=True)
        self.superuser = get_user_model().objects.create_user(
            username="presence-super", is_staff=True, is_superuser=True
        )
        self.web = Client()

    @staticmethod
    def student():
        ident = uuid4()
        return StudentRecord.objects.create(
            supabase_user_id=ident,
            email=f"{ident}@example.test",
            first_name="Private",
            last_name="Name",
            curriculum="caps",
            academic_level="Grade 7",
        )

    def pay(self, student):
        Enrollment.objects.create(student=student, course=self.course, status=Enrollment.Status.ACTIVE)
        return Payment.objects.create(
            student=student,
            course=self.course,
            status=Payment.Status.PAID,
            provider=Payment.Provider.PAYFAST,
            reference=f"presence-{student.pk}",
            amount=100,
            paid_at=self.now,
            gateway_verified_at=self.now,
        )

    def login_student(self, student=None):
        self.client.force_authenticate(
            SupabaseStudentPrincipal(student, str(student.supabase_user_id), student.email) if student else None,
        )

    def snapshot(self):
        self.web.force_login(self.superuser)
        response = self.web.get(self.data_url, secure=True)
        self.assertEqual(response.status_code, 200)
        self.assertIn("no-store", response["Cache-Control"])
        return response.json()

    def test_feature_off_has_no_positive_collection_but_withdrawal_works(self):
        self.login_student(self.learner)
        with self.settings(AMARIS_MATH_TUTOR_PRESENCE_ENABLED=False):
            access = self.client.get(reverse("student-math-tutor"), secure=True)
            self.assertIs(access.data["presence"], False)
            self.assertEqual(self.client.post(self.url, {}, format="json", secure=True).status_code, 404)
            MathTutorPresence.objects.create(student=self.learner, last_seen=self.now)
            self.assertEqual(self.snapshot()["active"], [])
            stopped = self.client.post(self.url, {"active": False}, format="json", secure=True)
            self.assertEqual(stopped.status_code, 204)
            self.assertIn("no-store", stopped["Cache-Control"])
            self.assertFalse(MathTutorPresence.objects.exists())

    def test_pulse_is_owner_only_idempotent_and_has_no_private_text(self):
        self.assertIn(self.client.post(self.url, {}, format="json", secure=True).status_code, (401, 403))
        other = self.student()
        self.login_student(other)
        self.assertEqual(self.client.post(self.url, {}, format="json", secure=True).status_code, 403)
        self.login_student(self.learner)
        self.assertIs(self.client.get(reverse("student-math-tutor"), secure=True).data["presence"], True)
        tainted = self.client.post(self.url, {"question": "Private work"}, format="json", secure=True)
        self.assertEqual(tainted.status_code, 400)
        self.assertFalse(MathTutorPresence.objects.exists())
        for _ in range(2):
            response = self.client.post(self.url, {}, format="json", secure=True)
            self.assertEqual(response.status_code, 204)
            self.assertIn("no-store", response["Cache-Control"])
        self.assertEqual(MathTutorPresence.objects.count(), 1)
        self.login_student(other)
        self.assertEqual(self.client.post(self.url, {"active": False}, format="json", secure=True).status_code, 204)
        self.assertTrue(MathTutorPresence.objects.filter(student=self.learner).exists())

    def test_superuser_only_dashboard_and_pseudonymous_live_roster(self):
        self.assertEqual(self.web.get(self.admin_url, secure=True).status_code, 302)
        self.assertEqual(self.web.get(self.data_url, secure=True).status_code, 302)
        self.web.force_login(self.ordinary_staff)
        for url in (self.admin_url, self.data_url):
            self.assertEqual(self.web.get(url, secure=True).status_code, 403)
        self.web.force_login(self.superuser)
        page = self.web.get(self.admin_url, secure=True)
        self.assertContains(page, "AI Tutor live monitor")
        self.assertContains(page, 'id="ai-ops-total"')
        self.assertIn("no-store", page["Cache-Control"])
        self.assertEqual(self.web.post(self.data_url, secure=True).status_code, 405)
        self.assertContains(self.web.get(reverse("admin:index"), secure=True), "AI Tutor live monitor")

        ended = self.student()
        self.pay(ended)
        outsider = self.student()
        MathTutorPresence.objects.bulk_create(
            [
                MathTutorPresence(student=self.learner, last_seen=self.now - timedelta(seconds=7)),
                MathTutorPresence(student=ended, last_seen=self.now - timedelta(seconds=91)),
                MathTutorPresence(student=outsider, last_seen=self.now),
            ]
        )
        data = self.snapshot()
        self.assertEqual(data["window_seconds"], 90)
        self.assertEqual(data["active_count"], 1)
        self.assertRegex(data["active"][0]["learner_ref"], r"^Learner [a-f0-9]{12}$")
        self.assertEqual(set(data["active"][0]), {"learner_ref", "age_seconds"})
        self.assertNotIn(self.learner.email, str(data))
        self.assertNotIn(str(self.learner.supabase_user_id), str(data))
        self.assertNotIn("Private Name", str(data))
        self.payment.gateway_verified_at = None
        self.payment.save(update_fields=("gateway_verified_at",))
        self.assertEqual(self.snapshot()["active_count"], 0)
        # After revocation, stop still works, whereas a new pulse is denied.
        self.login_student(self.learner)
        self.assertEqual(self.client.post(self.url, {}, format="json", secure=True).status_code, 403)
        self.assertEqual(self.client.post(self.url, {"active": False}, format="json", secure=True).status_code, 204)
        self.assertFalse(MathTutorPresence.objects.filter(student=self.learner).exists())

    def test_stale_cleanup_is_bounded_and_milestones_exclude_old_attempts(self):
        other = self.student()
        MathTutorPresence.objects.bulk_create(
            [
                MathTutorPresence(student=self.learner, last_seen=self.now - timedelta(seconds=301)),
                MathTutorPresence(student=other, last_seen=self.now - timedelta(seconds=100)),
            ]
        )
        command_output = StringIO()
        call_command("prune_math_tutor_presence", stdout=command_output)
        self.assertIn("rows removed: 1", command_output.getvalue())
        self.assertNotIn(str(self.learner.pk), command_output.getvalue().partition(": ")[0])
        self.assertEqual(list(MathTutorPresence.objects.values_list("student_id", flat=True)), [other.pk])
        for elapsed in (60, 60 * 60 * 25):
            at = self.now - timedelta(seconds=elapsed)
            MathTutorActivity.objects.create(
                student=self.learner,
                day=at.date(),
                slot=1,
                attempt=uuid4(),
                track="caps-mathematics",
                level="7",
                topic="linear-equations",
                started_at=at,
                deadline_at=at + timedelta(minutes=12),
                marked_at=at + timedelta(seconds=6),
                corrections_at=at + timedelta(seconds=10),
                status="final",
                earned_marks=4,
                possible_marks=5,
                rubric=[],
                readings=[],
            )
        result = self.snapshot()
        counts = {entry["key"]: entry["count"] for entry in result["milestones"]}
        self.assertEqual(result["activity_window_hours"], 24)
        self.assertEqual(
            {key: counts[key] for key in ("assigned", "marked", "corrected")},
            {"assigned": 1, "marked": 1, "corrected": 1},
        )

    def test_migration_enables_rls(self):
        if connection.vendor != "postgresql":
            self.skipTest("PostgreSQL row security assertion")
        with connection.cursor() as cursor:
            cursor.execute("SELECT relrowsecurity FROM pg_class WHERE relname = 'content_mathtutorpresence'")
            self.assertEqual(cursor.fetchone(), (True,))
