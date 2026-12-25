"""Super admins see every student by name, what they are doing now and what they did. Nobody else does."""

import uuid
from datetime import timedelta
from unittest.mock import patch

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.db import OperationalError
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from student_support.models import StudentSupportThread, StudentSupportTurn

from .authentication import SupabaseStudentAuthentication, SupabaseStudentPrincipal
from .live_activity import live_activity
from .live_students import EVENTS, live_student, live_students
from .models import (
    Course,
    CourseCategory,
    CourseModule,
    Enrollment,
    Lesson,
    LiveClassBooking,
    StudentRecord,
    TutorAvailabilitySlot,
)
from .student_page_models import StudentPageView
from .student_pages import forget_old_pages, note_page, page_of
from .tutor_academic_models import TutorAcademicRecord


@override_settings(
    STORAGES={
        **settings.STORAGES,
        "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
    },
)
class LiveStudentsTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        users = get_user_model()
        cls.boss = users.objects.create_superuser("boss")
        cls.staff = users.objects.create_user("staff", is_staff=True)
        cls.tutor = users.objects.create_user("tutor", first_name="Naledi", last_name="Mokoena")
        cls.thabo = cls.make("Thabo", "Zulu", mobile="+27 82 555 0101", academic_level="Grade 11")
        cls.lerato = cls.make("Lerato", "Dube", mobile="+27 82 555 0202", academic_level="Grade 9")
        course = Course.objects.create(
            category=CourseCategory.objects.create(name="Maths", slug="maths"),
            title="Algebra",
            slug="algebra",
            price=100,
        )
        module = CourseModule.objects.create(course=course, title="Start", order=1)
        Lesson.objects.create(module=module, title="Factors", slug="factors", order=1)
        cls.course = course

    @classmethod
    def make(cls, first, last, **fields):
        return StudentRecord.objects.create(
            supabase_user_id=uuid.uuid4(),
            email=f"{first}@example.test".lower(),
            first_name=first,
            last_name=last,
            curriculum="caps",
            **fields,
        )

    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)

    def booking(self, student, **fields):
        now = timezone.now()
        slot = TutorAvailabilitySlot.objects.create(
            tutor=self.tutor, programme="caps", subject="mathematics", level="Grade 11", requested=True,
            starts_at=now - timedelta(minutes=20), ends_at=now + timedelta(minutes=40),
            zoom_join_url="https://zoom.example.test/1",
        )  # fmt: skip
        key = uuid.uuid4().hex
        return LiveClassBooking.objects.create(
            reference=key, idempotency_key=key, student=student, slot=slot, programme="caps", subject="mathematics",
            level="Grade 11", topic="Functions", status="confirmed", **fields,
        )  # fmt: skip

    def test_only_superusers_can_open_it_and_nothing_is_stored_by_the_browser(self):
        pages = (
            ("get", reverse("admin:amaris_live_student", args=[self.thabo.pk]), "post"),
            ("get", reverse("admin:amaris_live_student_data", args=[self.thabo.pk]), "post"),
            ("post", reverse("admin:amaris_live_students_data"), "get"),
        )
        for method, url, other in pages:
            with self.subTest(url=url):
                self.assertEqual(getattr(self.client, method)(url, secure=True).status_code, 302)
                self.client.force_login(self.staff)
                self.assertEqual(getattr(self.client, method)(url, secure=True).status_code, 403)
                self.client.force_login(self.boss)
                answer = getattr(self.client, method)(url, secure=True)
                self.assertEqual(answer.status_code, 200)
                self.assertIn("no-store", answer["Cache-Control"])
                self.assertEqual(getattr(self.client, other)(url, secure=True).status_code, 405)
                self.client.logout()
        self.client.force_login(self.boss)
        self.assertEqual(
            self.client.get(reverse("admin:amaris_live_student", args=[99999]), secure=True).status_code, 404
        )

    def test_the_list_has_each_student_with_contact_grade_and_marks(self):
        TutorAcademicRecord.objects.create(booking=self.booking(self.thabo), recorded_by=self.tutor, score=70)
        Enrollment.objects.create(student=self.thabo, course=self.course, status="active", progress_percent=40)
        rows = {row["name"]: row for row in live_students()["students"]}
        thabo = rows["Thabo Zulu"]
        self.assertEqual(
            (thabo["email"], thabo["mobile"], thabo["grade"]), ("thabo@example.test", "+27 82 555 0101", "Grade 11")
        )
        self.assertEqual((thabo["marks"], thabo["courses"]), ((70, 1), (40, 1)))
        self.assertEqual((thabo["now"]["state"], thabo["now"]["text"]), ("class", "Booked in a live class: Functions"))
        self.assertIsNone(rows["Lerato Dube"]["now"])
        self.assertIsNone(rows["Lerato Dube"]["marks"])

    def test_the_open_page_is_shown_until_the_student_leaves(self):
        now = timezone.now()
        note_page(self.lerato, *page_of("/learn/algebra/factors"), now=now - timedelta(minutes=4))
        note_page(self.lerato, *page_of("/learn/algebra/factors"), now=now)
        self.assertEqual(StudentPageView.objects.count(), 1)
        data = live_students()
        self.assertEqual((data["here"], data["students"][0]["name"]), (1, "Lerato Dube"))
        self.assertEqual(data["students"][0]["now"]["text"], "In a lesson: Factors (Algebra)")
        self.assertEqual(data["students"][0]["now"]["detail"], "For 4 min")
        self.assertEqual([row["name"] for row in live_students(show="online")["students"]], ["Lerato Dube"])
        tiles = {tile["name"]: tile["value"] for tile in live_activity("day")["tiles"]}
        self.assertGreaterEqual(tiles["Students active"], 1)
        with patch("content.live_students.timezone.now", return_value=now + timedelta(minutes=3)):
            self.assertEqual(live_students(show="online")["students"], [])
            self.assertIsNone(live_student(self.lerato)["now"])

    def test_search_finds_every_word_in_any_detail(self):
        for text, names in (
            ("zulu", ["Thabo Zulu"]),
            ("0202", ["Lerato Dube"]),
            ("grade 9 lerato", ["Lerato Dube"]),
            ("thabo@example", ["Thabo Zulu"]),
            ("nobody", []),
        ):
            with self.subTest(text=text):
                self.assertEqual([row["name"] for row in live_students(text)["students"]], names)

    def test_pages_of_students_stay_in_range(self):
        for number in range(30):
            self.make(f"S{number}", "Test")
        first, last = live_students(page=1), live_students(page=99)
        self.assertEqual((first["pages"], last["page"], len(first["students"]), len(last["students"])), (2, 2, 25, 7))
        self.assertFalse({row["id"] for row in first["students"]} & {row["id"] for row in last["students"]})

    def test_one_student_shows_what_they_did_but_not_what_they_wrote(self):
        self.booking(self.thabo, gateway_verified_at=timezone.now(), amount=250)
        note_page(self.thabo, "library")
        note_page(self.lerato, "orders")
        thread = StudentSupportThread.objects.create(student=self.thabo)
        StudentSupportTurn.objects.create(
            thread=thread, request_id=uuid.uuid4(), kind="complaint", message="secret words", reply="secret words"
        )
        data = live_student(self.thabo)
        texts = [event["text"] for event in data["events"]]
        for text in (
            "Created an account",
            "Booked a live class: Functions",
            "Paid for a live class: Functions",
            "In the Library",
            "Sent a complaint",
        ):
            self.assertIn(text, texts)
        self.assertNotIn("secret words", str(data))
        self.assertNotIn("Looking at orders", texts)
        self.assertEqual(data["classes"][0]["topic"], "Functions")

    def test_earlier_activity_follows_without_gaps_or_repeats(self):
        now = timezone.now()
        StudentPageView.objects.bulk_create(
            StudentPageView(
                student=self.thabo, page="other", item=str(n), opened_at=now - timedelta(minutes=n // 2),
                last_seen_at=now - timedelta(minutes=n // 2),
            )
            for n in range(2 * EVENTS + 5)
        )  # fmt: skip
        StudentRecord.objects.filter(pk=self.thabo.pk).update(created_at=now - timedelta(days=30))
        self.thabo.refresh_from_db()
        self.client.force_login(self.boss)
        url = reverse("admin:amaris_live_student_data", args=[self.thabo.pk])
        data = self.client.get(url, secure=True).json()
        total = len(data["events"])
        while data["more"]:
            data = self.client.get(url, {"before": data["more"]}, secure=True).json()
            total += len(data["events"])
        self.assertEqual(total, 2 * EVENTS + 6)
        self.assertEqual(self.client.get(url, {"before": "2026-99-99T99:99"}, secure=True).status_code, 200)

    def test_the_page_still_works_when_the_assistant_database_is_down(self):
        with (
            patch("content.live_students.connections") as connections,
            patch("content.live_students.AssistantTurn.objects.filter") as asked,
        ):
            connections.databases = {"assistant": {}}
            asked.return_value.order_by.return_value.values_list.return_value.__getitem__.side_effect = OperationalError
            for _ in range(2):
                data = live_student(self.thabo)
                self.assertTrue(data["assistant_missing"])
                self.assertEqual(data["events"][-1]["text"], "Created an account")
            self.assertEqual(asked.call_count, 1)
        self.assertFalse(live_student(self.thabo)["assistant_missing"])

    def test_page_history_is_deleted_after_90_days(self):
        now = timezone.now()
        note_page(self.thabo, "home", now=now - timedelta(days=91))
        note_page(self.thabo, "home", now=now - timedelta(days=89))
        forget_old_pages()
        self.assertEqual(StudentPageView.objects.count(), 1)

    def test_addresses_become_pages(self):
        for path, page in (
            ("/", ("home", "")),
            ("/dashboard/", ("dashboard", "")),
            ("/learn/algebra/factors", ("lesson", "algebra/factors")),
            ("/courses/algebra", ("course", "algebra")),
            ("/book-online-live-class/secret-reference", ("booking_payment", "")),
            ("/made/up", ("other", "")),
        ):
            with self.subTest(path=path):
                self.assertEqual(page_of(path), page)


class StudentPresenceTests(TestCase):
    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        self.student = LiveStudentsTests.make("Thabo", "Zulu")
        self.url = reverse("student-presence")

    def send(self, body):
        signed_in = SupabaseStudentPrincipal(self.student, str(self.student.supabase_user_id), self.student.email)
        with patch.object(SupabaseStudentAuthentication, "authenticate", return_value=(signed_in, None)):
            return self.client.post(self.url, body, content_type="application/json", secure=True)

    def test_a_visitor_is_refused(self):
        answer = self.client.post(self.url, {"path": "/"}, content_type="application/json", secure=True)
        self.assertIn(answer.status_code, (401, 403))
        self.assertFalse(StudentPageView.objects.exists())

    def test_the_page_is_saved_without_a_query(self):
        self.assertEqual(self.send({"path": "/dashboard/library"}).status_code, 204)
        view = StudentPageView.objects.get()
        self.assertEqual((view.student, view.page, view.item), (self.student, "library", ""))
        for path in ("/dashboard?token=1", "https://elsewhere.test/", "", "/" + "a" * 401):
            self.assertEqual(self.send({"path": path}).status_code, 400)
        self.assertEqual(StudentPageView.objects.count(), 1)
