"""The admin's live activity page counts only what the academy recorded, and shows it to superusers only."""

import json
import tempfile
import uuid
from contextlib import redirect_stdout
from datetime import UTC, datetime, timedelta
from io import StringIO
from pathlib import Path
from unittest import skipUnless
from unittest.mock import Mock, patch

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.cache import cache
from django.db import DatabaseError, connection
from django.test import TestCase, TransactionTestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from content.live_activity import RANGES, _pie, live_activity
from content.management.commands.export_workflow_snapshot import watch, write_snapshot
from content.models import LiveClassBooking, StudentRecord, TutorAvailabilitySlot


@override_settings(
    STORAGES={
        **settings.STORAGES,
        "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
    },
    AIRFLOW_DASHBOARD_DATABASE_URL="",
)
class LiveActivityTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        users = get_user_model()
        cls.boss = users.objects.create_superuser("boss")
        cls.staff = users.objects.create_user("staff", is_staff=True)
        cls.tutor = users.objects.create_user("tutor", first_name="Naledi", last_name="Mokoena")
        cls.tutor.groups.add(Group.objects.get_or_create(name="Tutors")[0])
        cls.student = StudentRecord.objects.create(
            supabase_user_id=uuid.uuid4(), email="private@example.test", first_name="Thabo", last_name="<b>Zulu</b>"
        )

    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)

    def booking(self, starts_in, made_ago=timedelta(minutes=1), **fields):
        now = timezone.now()
        slot = TutorAvailabilitySlot.objects.create(
            tutor=self.tutor,
            programme="caps",
            subject="mathematics",
            level="Grade 11",
            starts_at=now + starts_in,
            ends_at=now + starts_in + timedelta(hours=1),
            zoom_join_url="https://zoom.example.test/1",
            requested=True,
        )
        key = uuid.uuid4().hex
        row = LiveClassBooking.objects.create(
            reference=key, idempotency_key=key, student=self.student, slot=slot, programme="caps",
            subject="mathematics", level="Grade 11", topic="Functions", **fields,
        )  # fmt: skip
        LiveClassBooking.objects.filter(pk=row.pk).update(created_at=now - made_ago)
        return row

    def parts(self, data, title):
        return {part["name"]: part["value"] for pie in data["pies"] if pie["title"] == title for part in pie["parts"]}

    def test_only_superusers_can_read_it(self):
        for route in ("amaris_live_activity", "amaris_live_activity_data"):
            url = reverse(f"admin:{route}")
            self.assertEqual(self.client.get(url, secure=True).status_code, 302)
            self.client.force_login(self.staff)
            self.assertEqual(self.client.get(url, secure=True).status_code, 403)
            self.client.force_login(self.boss)
            answer = self.client.get(url, secure=True)
            self.assertEqual(answer.status_code, 200)
            self.assertIn("no-store", answer["Cache-Control"])
            self.assertEqual(self.client.post(url, secure=True).status_code, 405)
            self.client.logout()

    def test_every_period_works_with_no_records(self):
        StudentRecord.objects.all().delete()
        for name in [*RANGES, "nonsense"]:
            with self.subTest(name=name):
                data = live_activity(name)
                self.assertEqual(len(data["line"]["labels"]), len(data["line"]["series"][0]["values"]))
                self.assertEqual(data["line"]["series"][0]["total"], 0)
                self.assertIsNone(data["airflow"])

    def test_figures_follow_the_records(self):
        now = timezone.now()
        self.booking(timedelta(minutes=-20), status="confirmed", gateway_verified_at=now, amount=250)
        self.booking(timedelta(days=2), status="requested")
        answered = self.booking(
            timedelta(days=3), made_ago=timedelta(hours=2), status="declined", tutor_answered_at=now
        )
        self.booking(timedelta(days=-9), made_ago=timedelta(days=10), status="completed")
        data = live_activity("day")
        tiles = {tile["name"]: tile["value"] for tile in data["tiles"]}
        self.assertEqual(tiles["Live classes now"], 1)
        self.assertEqual(tiles["Tutors teaching"], 1)
        self.assertEqual(tiles["Waiting for a tutor"], 1)
        self.assertEqual(tiles["Students active"], 1)
        totals = {row["key"]: row["total"] for row in data["line"]["series"]}
        # One account, three classes booked and one paid. The class of ten days ago is outside the period.
        self.assertEqual(totals, {"student": 5, "tutor": 1, "admin": 0})
        self.assertEqual(
            self.parts(data, "Live class bookings"),
            {"Confirmed or finished": 1, "Waiting for tutor": 1, "Declined, cancelled or expired": 1},
        )
        self.assertEqual(self.parts(data, "Payments"), {"Paid": 1})
        speed = {row["name"]: row["value"] for row in data["histograms"][2]["bins"]}
        self.assertEqual(speed["1–3 h"], 1)
        self.assertEqual(sum(speed.values()), 1)
        self.assertEqual(sum(row["value"] for row in data["histograms"][0]["bins"]), 3)
        cache.clear()
        self.assertEqual(self.parts(live_activity("month"), "Live class bookings")["Confirmed or finished"], 2)
        self.assertTrue(answered.pk)

    def test_the_feed_names_people_but_never_their_contact_details(self):
        self.booking(timedelta(days=3), status="declined", tutor_answered_at=timezone.now())
        self.client.force_login(self.boss)
        answer = self.client.get(reverse("admin:amaris_live_activity_data"), secure=True)
        self.assertNotContains(answer, "private@example.test")
        rows = {(row["who"], row["name"], row["did"]) for row in answer.json()["feed"]}
        self.assertIn(("tutor", "Naledi Mokoena", "Answered a class request"), rows)
        self.assertIn(("student", "Thabo <b>Zulu</b>", "Booked a live class"), rows)

    def test_a_pie_never_has_more_than_five_parts(self):
        pie = _pie("x", "", [(str(n), n) for n in range(8)])
        self.assertEqual([part["value"] for part in pie["parts"]], [7, 6, 5, 4, 6])
        self.assertEqual(pie["parts"][-1]["name"], "Other")


class WorkflowSnapshotWatchTests(TestCase):
    def test_it_writes_once_a_quarter_keeps_the_newest_and_survives_a_database_fault(self):
        with tempfile.TemporaryDirectory() as folder:
            directory = Path(folder)
            for hour in range(10):
                (directory / f"snapshot-20260101T{hour:02d}00Z.json").write_text("{}")
            at = datetime(2026, 12, 25, 12, 15, 5, tzinfo=UTC)
            moments = [at.replace(minute=14), at, at + timedelta(seconds=20), at + timedelta(minutes=15)]
            stopping = Mock()
            stopping.is_set.side_effect = [False] * len(moments) + [True]
            with (
                patch("content.management.commands.export_workflow_snapshot.timezone.now", side_effect=moments),
                patch(
                    "content.management.commands.export_workflow_snapshot.collect", side_effect=[{}, DatabaseError("x")]
                ) as collect,
                patch("content.management.commands.export_workflow_snapshot.connections"),
                redirect_stdout(StringIO()) as output,
            ):
                watch(directory, stopping)
            names = sorted(path.name for path in directory.glob("snapshot-*.json"))
            self.assertEqual(len(names), 8)
            self.assertEqual(names[-1], "snapshot-20261225T1215Z.json")
            self.assertEqual(collect.call_count, 2)
            self.assertIn("failed: DatabaseError", output.getvalue())
            self.assertTrue((directory / "alive").exists())


@skipUnless(connection.vendor == "postgresql", "Only PostgreSQL has read-only transactions")
class WorkflowSnapshotReadOnlyTests(TransactionTestCase):
    def test_the_counts_come_from_a_transaction_that_cannot_change_data(self):
        def collect(now):
            with connection.cursor() as cursor:
                cursor.execute("SHOW transaction_read_only")
                return {"read_only": cursor.fetchone()[0]}

        with (
            tempfile.TemporaryDirectory() as folder,
            patch("content.management.commands.export_workflow_snapshot.collect", side_effect=collect),
        ):
            path = write_snapshot(Path(folder))
            self.assertEqual(json.loads(path.read_text()), {"read_only": "on"})
