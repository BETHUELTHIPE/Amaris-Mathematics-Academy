import json
import time
import uuid
from datetime import timedelta
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.db import connection
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from .models import LiveClassBooking, StudentRecord, TutorAvailabilitySlot, VideoAsset
from .tutor_academic_models import TutorAcademicRecord, TutorZoomPresence
from .zoom_attendance_views import signed_digest


class TutorWorkflowsTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        users = get_user_model().objects
        cls.admin = users.create_superuser("workflow-admin")
        cls.staff = users.create_user("workflow-staff", is_staff=True)
        cls.tutor = users.create_user(
            "workflow-tutor", email="tutor@example.test", first_name="Maya", last_name="Ndlovu"
        )
        cls.idle = users.create_user("idle-tutor", first_name="No Current Session")
        group = Group.objects.get_or_create(name="Tutors")[0]
        group.user_set.add(cls.tutor, cls.idle)
        now = timezone.now()
        cls.slot = TutorAvailabilitySlot.objects.create(
            tutor=cls.tutor,
            programme="caps",
            subject="mathematics",
            level="Grade 12",
            starts_at=now - timedelta(minutes=20),
            ends_at=now + timedelta(minutes=40),
            zoom_join_url="https://academy.zoom.us/j/12345678901?pwd=not-for-display",
        )
        cls.student = StudentRecord.objects.create(
            supabase_user_id=uuid.uuid4(), email="student@example.test", first_name="Private", last_name="Student"
        )
        cls.booking = LiveClassBooking.objects.create(
            slot=cls.slot,
            student=cls.student,
            reference="DEMO-LIVE-CLASS",
            idempotency_key="tutor-ops-fixture",
            programme="caps",
            subject="mathematics",
            level="Grade 12",
            topic="Algebra",
            status=LiveClassBooking.Status.CONFIRMED,
            gateway_verified_at=now - timedelta(hours=1),
        )
        VideoAsset.objects.create(
            title="Example lesson upload", submitted_by=cls.tutor, provider="s3", aws_media_key="not-for-display"
        )
        cls.signal_at = now - timedelta(minutes=5)

    def signal(self, *, present=True, at=None, account="academy", participant="verified-host", email=None, signed=True):
        data = {
            "event": "meeting.participant_joined" if present else "meeting.participant_left",
            "payload": {
                "account_id": account,
                "object": {
                    "id": 12345678901,
                    "host_id": "verified-host",
                    "participant": {
                        "email": email or self.tutor.email,
                        "participant_user_id": participant,
                        "join_time" if present else "leave_time": (at or self.signal_at).isoformat(),
                    },
                },
            },
        }
        raw = json.dumps(data).encode()
        stamp = str(int(time.time()))
        digest = signed_digest("fixture-secret", b"v0:" + stamp.encode() + b":" + raw)
        return self.client.post(
            reverse("zoom-attendance-webhook"),
            raw,
            content_type="application/json",
            HTTP_X_ZM_REQUEST_TIMESTAMP=stamp,
            HTTP_X_ZM_SIGNATURE="v0=" + digest if signed else "bad",
            secure=True,
        )

    @patch.dict(
        "os.environ",
        {
            "ZOOM_TUTOR_PRESENCE_ENABLED": "true",
            "ZOOM_ATTENDANCE_WEBHOOK_SECRET": "fixture-secret",
            "ZOOM_ATTENDANCE_ACCOUNT_ID": "academy",
        },
    )
    def test_signed_host_join_leave_rejoin_replay_and_window(self):
        self.client.force_login(self.admin)
        route = reverse("admin:amaris_tutor_workflows")
        self.assertEqual(self.signal(signed=False).status_code, 403)
        self.assertEqual(self.signal(account="wrong").status_code, 403)
        self.assertEqual(self.signal(participant="other").status_code, 204)
        self.assertFalse(TutorZoomPresence.objects.exists())
        self.assertEqual(self.signal().status_code, 204)
        self.assertTrue(TutorZoomPresence.objects.get().present)
        self.assertFalse(TutorAcademicRecord.objects.exists())
        after_join = self.client.get(route, {"status": "present", "fragment": 1}, secure=True)
        self.assertContains(after_join, "Maya Ndlovu")
        self.assertContains(after_join, "STEP 3")
        self.assertEqual(after_join.context["page_obj"][0].workflow_steps[2].state, "done")
        self.assertEqual(after_join.context["status_bars"][0][2], 1)
        self.assertEqual(after_join["X-Amaris-Workflow-Fragment"], "1")
        self.assertIn("no-store", after_join["Cache-Control"])

        self.signal(present=False, at=self.signal_at + timedelta(seconds=1))
        self.signal()  # A late delivery cannot resurrect a departed host.
        self.assertFalse(TutorZoomPresence.objects.get().present)
        self.signal(at=self.signal_at + timedelta(seconds=2))
        self.assertTrue(TutorZoomPresence.objects.get().present)
        self.signal(present=False, at=self.signal_at + timedelta(seconds=2))
        self.assertFalse(TutorZoomPresence.objects.get().present)
        self.signal(at=self.signal_at + timedelta(seconds=3))
        self.slot.ends_at = timezone.now() - timedelta(seconds=1)
        self.slot.save(update_fields=["ends_at"])
        expired = self.client.get(route, {"fragment": 1}, secure=True)
        self.assertEqual(expired.context["status_bars"][0][2], 0)

    @patch.dict("os.environ", {"ZOOM_TUTOR_PRESENCE_ENABLED": "false"})
    def test_admin_dashboard_and_charts_do_not_publish_private_data(self):
        route = reverse("admin:amaris_tutor_workflows")
        self.assertEqual(self.client.get(route, {"fragment": 1}, secure=True).status_code, 302)
        self.client.force_login(self.staff)
        self.assertEqual(self.client.get(route, {"fragment": 1}, secure=True).status_code, 403)
        self.client.force_login(self.admin)
        TutorZoomPresence.objects.create(
            booking=self.booking, tutor=self.tutor, changed_at=self.signal_at, present=True
        )
        result = self.client.get(route, secure=True)
        for text in ("Tutor Workflows", "Example lesson upload", "Maya Ndlovu", "No Current Session", "<meter"):
            self.assertContains(result, text)
        for text in ("not-for-display", "student@example.test", "tutor@example.test", "12345678901"):
            self.assertNotContains(result, text)
        self.assertEqual([row[2] for row in result.context["status_bars"]], [0, 1, 1])
        self.assertEqual(result.context["uploads_total"], 1)
        teacher = next(row for row in result.context["page_obj"] if row.pk == self.tutor.pk)
        self.assertEqual(teacher.workflow_steps[2].state, "not-applicable")
        videos = next(section for section in result.context["sections"] if section["slug"] == "lesson-videos")
        self.assertEqual([s.state for s in videos["rows"][0]["steps"]], ["done", "waiting", "waiting"])
        uploaders = self.client.get(route, {"status": "uploaded"}, secure=True)
        self.assertEqual([row.pk for row in uploaders.context["page_obj"]], [self.tutor.pk])
        self.assertEqual(self.client.post(route, secure=True).status_code, 405)
        self.assertContains(self.client.get(reverse("admin:index"), secure=True), "Tutor Workflows")

    def test_presence_table_has_row_security_in_postgresql(self):
        if connection.vendor != "postgresql":
            self.skipTest("PostgreSQL policy check")
        with connection.cursor() as cursor:
            cursor.execute("SELECT relrowsecurity FROM pg_class WHERE oid = 'content_tutorzoompresence'::regclass")
            self.assertEqual(cursor.fetchone(), (True,))
