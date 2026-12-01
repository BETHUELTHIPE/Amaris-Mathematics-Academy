"""Tutor analytics: correctness, privacy and access control. No live services."""

import uuid
from datetime import UTC, datetime, timedelta
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.test import TestCase
from django.urls import reverse
from rest_framework.test import APIClient

from content.authentication import SupabaseStudentAuthentication
from content.models import LiveClassBooking, StudentRecord, TutorAvailabilitySlot
from content.services.tutor_analytics import build_tutor_analytics

# Wednesday 2026-12-02 10:00 UTC (12:00 SAST); the current ISO week starts Monday 2026-11-30.
NOW = datetime(2026, 12, 2, 10, 0, tzinfo=UTC)
S = LiveClassBooking.Status


class TutorAnalyticsTests(TestCase):
    def setUp(self):
        group = Group.objects.create(name="Tutors")
        model = get_user_model()
        self.tutor = model.objects.create_user(
            username="ta", email="ta@example.test", first_name="Thandi", last_name="Nkosi"
        )
        self.tutor.groups.add(group)
        self.other = model.objects.create_user(username="tb", email="tb@example.test")
        self.other.groups.add(group)
        self.ana = self.student("Ana", "Mokoena", 1)
        self.ben = self.student("Ben", "Dlamini", 2)
        self.cara = self.student("Cara", "Naidoo", 3)
        self.sequence = 0

    def student(self, first, last, number):
        return StudentRecord.objects.create(
            supabase_user_id=uuid.UUID(f"00000000-0000-4000-8000-0000000004{number:02d}"),
            email=f"{first.lower()}@example.test",
            first_name=first,
            last_name=last,
        )

    def booking(
        self,
        student,
        *,
        status,
        start,
        hours=1,
        tutor=None,
        subject="mathematics",
        topic="Algebra",
        paid=True,
        level="Grade 11",
    ):
        self.sequence += 1
        start = start + timedelta(minutes=self.sequence)  # slots are unique per tutor and start time
        slot = TutorAvailabilitySlot.objects.create(
            tutor=tutor or self.tutor,
            programme="caps",
            subject=subject,
            level=level,
            starts_at=start,
            ends_at=start + timedelta(hours=hours),
            zoom_join_url="https://zoom.example.test/j/1",
            is_active=True,
        )
        return LiveClassBooking.objects.create(
            reference=f"LCB-an-{self.sequence}",
            idempotency_key=f"an-{self.sequence}",
            student=student,
            slot=slot,
            programme="caps",
            subject=subject,
            level=level,
            topic=topic,
            status=status,
            paid_at=NOW if paid else None,
        )

    def analytics(self, weeks=4):
        return build_tutor_analytics(self.tutor, weeks=weeks, now=NOW)

    def test_hours_sessions_and_delivery_rate(self):
        self.booking(self.ana, status=S.COMPLETED, start=NOW - timedelta(days=1), hours=2)  # this week
        self.booking(self.ana, status=S.CONFIRMED, start=NOW - timedelta(days=9), hours=1)  # ended, awaiting
        self.booking(self.ben, status=S.CONFIRMED, start=NOW + timedelta(days=2), hours=1)  # upcoming
        self.booking(self.ben, status=S.CANCELLED, start=NOW - timedelta(days=3), hours=1)  # paid then cancelled
        self.booking(self.cara, status=S.CANCELLED, start=NOW - timedelta(days=3), paid=False)  # never paid: ignored
        self.booking(self.cara, status=S.PENDING_PAYMENT, start=NOW + timedelta(days=1), paid=False)
        overview = self.analytics()["overview"]
        self.assertEqual(overview["sessions_completed"], 1)
        self.assertEqual(overview["sessions_awaiting_completion"], 1)
        self.assertEqual(overview["sessions_upcoming"], 1)
        self.assertEqual(overview["sessions_cancelled"], 1)
        self.assertEqual(overview["sessions_delivered"], 2)
        self.assertEqual(overview["hours_delivered_total"], 3.0)
        self.assertEqual(overview["average_session_hours"], 1.5)
        self.assertEqual(overview["delivery_rate"], 66.7)

    def test_weekly_buckets_start_on_monday_and_cover_the_requested_weeks(self):
        self.booking(
            self.ana, status=S.COMPLETED, start=NOW - timedelta(days=1), hours=2
        )  # Tue 1 Dec -> week of 30 Nov
        self.booking(
            self.ana, status=S.COMPLETED, start=NOW - timedelta(days=8), hours=1
        )  # Mon 24 Nov -> week of 23 Nov
        self.booking(self.ben, status=S.CANCELLED, start=NOW - timedelta(days=8))  # same week, cancelled
        self.booking(self.ben, status=S.COMPLETED, start=NOW - timedelta(days=200))  # outside a 4-week window
        weekly = self.analytics(weeks=4)["weekly"]
        self.assertEqual([w["week_start"] for w in weekly], ["2026-11-09", "2026-11-16", "2026-11-23", "2026-11-30"])
        self.assertEqual(weekly[-1]["completed"], 1)
        self.assertEqual(weekly[-1]["hours"], 2.0)
        self.assertEqual((weekly[-2]["completed"], weekly[-2]["cancelled"], weekly[-2]["hours"]), (1, 1, 1.0))
        self.assertEqual(sum(w["completed"] for w in weekly), 2)

    def test_weeks_are_clamped(self):
        self.assertEqual(self.analytics(weeks=1)["weeks"], 4)
        self.assertEqual(len(self.analytics(weeks=500)["weekly"]), 52)

    def test_students_only_include_people_with_a_paid_booking(self):
        self.booking(
            self.ana, status=S.COMPLETED, start=NOW - timedelta(days=2), topic="Calculus", subject="mathematics"
        )
        self.booking(self.ana, status=S.COMPLETED, start=NOW - timedelta(days=20), topic="Algebra")
        self.booking(self.ana, status=S.CANCELLED, start=NOW - timedelta(days=5))
        self.booking(self.cara, status=S.CANCELLED, start=NOW - timedelta(days=5), paid=False)
        students = self.analytics()["students"]
        self.assertEqual([s["name"] for s in students], ["Ana Mokoena"])
        ana = students[0]
        self.assertEqual((ana["sessions_delivered"], ana["sessions_cancelled"], ana["hours"]), (2, 1, 2.0))
        self.assertEqual(ana["recent_topics"], ["Calculus", "Algebra"])
        self.assertEqual(ana["first_session"], "2026-11-12")
        self.assertEqual(ana["last_session"], "2026-11-30")
        self.assertEqual(len(ana["monthly_sessions"]), 6)
        self.assertEqual(sum(m["sessions"] for m in ana["monthly_sessions"]), 2)
        self.assertNotIn("email", ana)
        self.assertEqual(len(ana["ref"]), 12)

    def test_hours_by_subject_and_other_tutors_are_excluded(self):
        self.booking(self.ana, status=S.COMPLETED, start=NOW - timedelta(days=2), hours=2, subject="mathematics")
        self.booking(self.ana, status=S.COMPLETED, start=NOW - timedelta(days=3), hours=1, subject="physical_sciences")
        self.booking(self.ben, status=S.COMPLETED, start=NOW - timedelta(days=2), hours=5, tutor=self.other)
        data = self.analytics()
        self.assertEqual(sum(row["hours"] for row in data["hours_by_subject"]), 3.0)
        self.assertEqual(data["overview"]["students_total"], 1)

    def test_empty_tutor_returns_zeros_not_errors(self):
        data = self.analytics()
        self.assertIsNone(data["overview"]["delivery_rate"])
        self.assertEqual(data["students"], [])
        self.assertEqual(data["overview"]["average_session_hours"], 0.0)
        self.assertEqual(len(data["weekly"]), 4)


class TutorAnalyticsApiTests(TestCase):
    def setUp(self):
        group = Group.objects.create(name="Tutors")
        model = get_user_model()
        self.tutor = model.objects.create_user(username="api-tutor", email="api.tutor@example.test")
        self.tutor.groups.add(group)
        model.objects.create_user(username="plain-student", email="plain.student@example.test")
        self.client = APIClient()

    def get(self, email, **params):
        payload = {"id": str(uuid.uuid4()), "email": email, "email_confirmed_at": "2026-10-01T12:00:00Z"}
        with patch.object(SupabaseStudentAuthentication, "_validate_token", return_value=payload):
            return self.client.get(
                reverse("tutor-analytics"), params, HTTP_AUTHORIZATION="Bearer synthetic-unit-test-token", secure=True
            )

    def test_requires_an_approved_tutor(self):
        self.assertEqual(self.client.get(reverse("tutor-analytics"), secure=True).status_code, 401)
        self.assertEqual(self.get("plain.student@example.test").status_code, 401)

    def test_tutor_gets_private_no_store_analytics(self):
        response = self.get("api.tutor@example.test", weeks="8")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Cache-Control"], "private, no-store")
        self.assertEqual(response.data["weeks"], 8)
        self.assertEqual(len(response.data["weekly"]), 8)
        self.assertIn("note", response.data)

    def test_invalid_weeks_is_a_client_error(self):
        self.assertEqual(self.get("api.tutor@example.test", weeks="abc").status_code, 400)
