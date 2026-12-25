"""Progress reports: only a parent who agreed gets one, once, about their own child, with what really happened."""

import uuid
from datetime import date, datetime, timedelta
from io import BytesIO
from unittest.mock import patch
from zoneinfo import ZoneInfo

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core import mail
from django.core.cache import cache
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from pypdf import PdfReader
from rest_framework.test import APIClient

from .authentication import SupabaseStudentAuthentication
from .models import (
    Course,
    CourseCategory,
    CourseModule,
    Enrollment,
    Lesson,
    LiveClassBooking,
    Payment,
    StudentRecord,
    TutorAvailabilitySlot,
)
from .parent_report_models import ParentContact, ProgressReport, StudentActivity
from .parent_report_tasks import deliver_parent_reports
from .payment_models import StudentAlert
from .services import parent_contacts
from .services.progress_reports import latest_period, report_figures, report_pdf
from .services.student_alerts import send_waiting_alerts
from .testing import REGISTRATION
from .tutor_academic_models import TutorAcademicRecord

SAST = ZoneInfo("Africa/Johannesburg")
BEFORE = datetime(2026, 12, 20, 12, tzinfo=SAST)
FIRST, SECOND = date(2026, 12, 28), date(2027, 1, 11)
Status = ParentContact.Status
ENABLED = override_settings(AMARIS_PARENT_REPORTS_ENABLED=True, PUBLIC_SITE_URL="https://academy.example.test")


def at(year, month, day, hour=12, minute=0):
    return datetime(year, month, day, hour, minute, tzinfo=SAST)


class Clock(TestCase):
    """Runs the job at a chosen moment."""

    def setUp(self):
        cache.clear()
        self.student = self.make_student("lerato", "Lerato", "Mokoena")

    def make_student(self, name, first, last, **fields):
        return StudentRecord.objects.create(
            supabase_user_id=uuid.uuid5(uuid.NAMESPACE_DNS, name),
            email=f"{name}@example.test",
            first_name=first,
            last_name=last,
            curriculum="caps",
            academic_level="Grade 12",
            **{"is_adult": False, **fields},
        )

    def agree(self, student, email, when=BEFORE):
        return ParentContact.objects.create(
            student=student, name="Nomsa", email=email, status=Status.CONFIRMED, confirmed_at=when
        )

    def run_at(self, moment):
        with patch("django.utils.timezone.now", return_value=moment):
            return deliver_parent_reports()


@ENABLED
class DeliveryTests(Clock):
    def test_the_first_report_is_due_on_the_monday_after_two_weeks_and_then_every_two_weeks(self):
        for moment, expected in (
            (at(2026, 12, 26), None),
            (at(2027, 1, 11, 7, 59), None),
            (at(2027, 1, 11, 8), FIRST),
            (at(2027, 1, 25, 7, 59), FIRST),
            (at(2027, 1, 25, 8), SECOND),
        ):
            with self.subTest(moment=moment):
                self.assertEqual(latest_period(moment), expected)

    def test_each_parent_gets_one_report_about_their_own_child(self):
        other = self.make_student("sipho", "Sipho", "Dlamini")
        self.agree(self.student, "nomsa@example.test")
        self.agree(other, "bongani@example.test")
        self.assertEqual(self.run_at(at(2027, 1, 11, 7)), 0)
        self.assertEqual(self.run_at(at(2027, 1, 11, 9)), 2)
        self.assertEqual(self.run_at(at(2027, 1, 12)), 0)
        self.assertEqual(
            {tuple(m.to): m.subject.split("'")[0] for m in mail.outbox},
            {("nomsa@example.test",): "Lerato", ("bongani@example.test",): "Sipho"},
        )
        first = next(m for m in mail.outbox if m.to == ["nomsa@example.test"])
        text = "".join(page.extract_text() for page in PdfReader(BytesIO(first.attachments[0].content)).pages)
        self.assertIn("Lerato Mokoena", text)
        self.assertNotIn("Sipho", text + first.body)
        self.assertIn(f"https://academy.example.test/parent-reports/{self.student.parent_contact.token}", first.body)
        self.assertEqual(self.run_at(at(2027, 1, 25, 9)), 2)

    def test_nobody_gets_a_report_without_agreeing_or_after_stopping(self):
        contact = self.agree(self.student, "nomsa@example.test")
        for status in (Status.WAITING, Status.STOPPED, Status.REMOVED):
            ParentContact.objects.filter(pk=contact.pk).update(status=status)
            self.run_at(at(2027, 1, 11, 9))
        self.assertFalse(ProgressReport.objects.exists())
        self.assertFalse(mail.outbox)

    def test_a_report_waiting_to_go_never_reaches_a_parent_who_stopped_or_a_new_address(self):
        self.agree(self.student, "nomsa@example.test")
        with patch("content.parent_report_tasks.send_report", side_effect=OSError), self.assertRaises(OSError):
            self.run_at(at(2027, 1, 11, 9))
        self.assertEqual(ProgressReport.objects.get().last_error, "OSError")
        contact = self.student.parent_contact
        contact.email = "someone.else@example.test"
        parent_contacts.staff_changed_address(contact)
        contact.save()
        self.run_at(at(2027, 1, 11, 10))
        with patch("django.utils.timezone.now", return_value=at(2027, 1, 11, 11)):
            parent_contacts.answer(contact, agrees=True)
        self.run_at(at(2027, 1, 11, 12))
        self.assertFalse(mail.outbox)

    def test_one_address_that_fails_does_not_hold_up_the_others_and_is_tried_again(self):
        self.agree(self.student, "bad@example.test")
        self.agree(self.make_student("sipho", "Sipho", "Dlamini"), "good@example.test")
        from .services.progress_reports import send_report

        def flaky(report, contact):
            if contact.email.startswith("bad"):
                raise OSError
            send_report(report, contact)

        with patch("content.parent_report_tasks.send_report", side_effect=flaky), self.assertRaises(OSError):
            self.run_at(at(2027, 1, 11, 9))
        self.assertEqual([m.to for m in mail.outbox], [["good@example.test"]])
        self.assertEqual(self.run_at(at(2027, 1, 11, 10)), 1)

    @override_settings(AMARIS_PARENT_REPORTS_ENABLED=False)
    def test_nothing_is_sent_while_the_feature_is_off(self):
        self.agree(self.student, "nomsa@example.test")
        ParentContact.objects.create(student=self.make_student("a", "A", "B"), name="C", email="c@example.test")
        self.run_at(at(2027, 1, 11, 9))
        self.assertFalse(ProgressReport.objects.exists() or StudentAlert.objects.exists() or mail.outbox)


class FigureTests(Clock):
    def setUp(self):
        super().setUp()
        self.tutor = get_user_model().objects.create_user("thandi", first_name="Thandi", last_name="Nkosi")
        self.tutor.groups.add(Group.objects.get_or_create(name="Tutors")[0])

    def book(self, reference, starts, *, student=None, status="completed", paid=BEFORE, **record):
        slot = TutorAvailabilitySlot.objects.create(
            tutor=self.tutor,
            programme="caps",
            subject="mathematics",
            level="Grade 12",
            starts_at=starts,
            ends_at=starts + timedelta(hours=1),
            is_active=False,
        )
        booking = LiveClassBooking.objects.create(
            reference=reference,
            idempotency_key=reference,
            student=student or self.student,
            slot=slot,
            programme="caps",
            subject="mathematics",
            level="Grade 12",
            topic=f"Topic {reference}",
            status=status,
            gateway_verified_at=paid,
            paid_at=paid,
        )
        if record:
            TutorAcademicRecord.objects.create(booking=booking, recorded_by=self.tutor, **record)
        return booking

    def test_classes_count_from_the_first_midnight_to_the_last_and_only_for_this_student(self):
        self.book("before", at(2026, 12, 27, 23), attendance="attended")
        self.book("first", at(2026, 12, 28, 0), attendance="attended", score=60, homework="assigned")
        self.book("last", at(2027, 1, 10, 23), attendance="missed")
        self.book("after", at(2027, 1, 11, 0), status="confirmed")
        self.book("unpaid", at(2026, 12, 30), status="pending_payment", paid=None)
        self.book("other", at(2026, 12, 31), student=self.make_student("sipho", "Sipho", "Dlamini"), score=10)
        figures = report_figures(self.student, FIRST)
        self.assertEqual([row["reference"] for row in figures["classes"]], ["first", "last"])
        self.assertEqual((figures["attended"], figures["average_score"]), (1, 60))
        self.assertEqual([row["topic"] for row in figures["coming"]], ["Topic after"])

    def test_a_mark_given_after_the_report_is_in_the_next_one_once(self):
        booking = self.book("late", at(2027, 1, 8), attendance="attended", homework="assigned")
        ProgressReport.objects.create(
            student=self.student, period_start=FIRST, figures=report_figures(self.student, FIRST)
        )
        self.assertEqual(report_figures(self.student, SECOND)["updates"], [])
        TutorAcademicRecord.objects.filter(booking=booking).update(
            score=80, homework="submitted", homework_submitted_at=at(2027, 1, 12)
        )
        figures = report_figures(self.student, SECOND)
        self.assertEqual([row["score"] for row in figures["updates"]], [80])
        self.assertEqual((figures["average_score"], figures["homework"], figures["classes"]), (80, 1, []))

    def test_course_progress_shows_the_change_since_the_last_report(self):
        course = Course.objects.create(
            title="Algebra",
            slug="algebra",
            category=CourseCategory.objects.create(name="Maths", slug="maths"),
            curriculum="CAPS",
            academic_level="Grade 12",
            price=100,
            is_published=True,
        )
        module = CourseModule.objects.create(course=course, title="One", order=1, is_published=True)
        lesson = Lesson.objects.create(module=module, title="Surds", slug="surds", order=1, is_published=True)
        enrollment = Enrollment.objects.create(
            student=self.student,
            course=course,
            status="active",
            progress_percent=30,
            last_lesson=lesson,
            progress_updated_at=at(2027, 1, 5),
            enrolled_at=at(2026, 12, 1),
        )
        Payment.objects.create(
            reference="PAY-1",
            student=self.student,
            course=course,
            enrollment=enrollment,
            provider="payfast",
            amount=100,
            status="paid",
            paid_at=at(2027, 1, 2),
            gateway_verified_at=at(2027, 1, 2),
        )
        StudentActivity.objects.create(student=self.student, day=date(2027, 1, 5), kind="lesson", item="algebra/surds")
        StudentActivity.objects.create(student=self.student, day=date(2027, 1, 6), kind="lesson", item="algebra/surds")
        first = report_figures(self.student, FIRST)
        self.assertIsNone(first["courses"][0]["before"])  # Where they were before is not known.
        self.assertEqual((first["lessons"], first["days_used"]), (["Algebra: Surds"], 2))
        self.assertEqual([row["amount"] for row in first["payments"]], ["100.00"])
        report = ProgressReport.objects.create(student=self.student, period_start=FIRST, figures=first)
        self.assertIn("Algebra", PdfReader(BytesIO(report_pdf(report))).pages[0].extract_text())
        Enrollment.objects.update(progress_percent=70)
        self.assertEqual(report_figures(self.student, SECOND)["courses"][0]["before"], 30)
        self.assertEqual(report_figures(self.student, SECOND)["payments"], [])


@ENABLED
class ParentAgreementTests(Clock):
    def test_a_parent_is_asked_once_with_one_reminder_and_the_email_says_little(self):
        contact = ParentContact.objects.create(student=self.student, name="Nomsa", email="nomsa@example.test")
        start = timezone.now()
        for days, expected in ((0, 1), (1, 1), (8, 2), (30, 2)):
            with patch("django.utils.timezone.now", return_value=start + timedelta(days=days)):
                parent_contacts.ask_parents()
            self.assertEqual(StudentAlert.objects.count(), expected)
        send_waiting_alerts()
        message = mail.outbox[0]
        self.assertEqual(message.to, ["nomsa@example.test"])
        self.assertIn(f"https://academy.example.test/parent-reports/{contact.token}", message.body)
        self.assertIn("Lerato M.", message.body)
        self.assertNotIn("Mokoena", message.body)

    def test_the_link_lets_the_parent_agree_stop_and_start_again(self):
        contact = ParentContact.objects.create(student=self.student, name="Nomsa", email="nomsa@example.test")
        url = reverse("parent-page", args=[contact.token])
        response = self.client.get(url, secure=True)
        self.assertEqual(response.json(), {"student": "Lerato M.", "parent": "Nomsa", "status": "waiting"})
        self.assertIn("no-store", response["Cache-Control"])
        contact.refresh_from_db()
        self.assertEqual(contact.status, "waiting")  # Opening the page agrees to nothing.
        for agrees, status in ((True, "confirmed"), (False, "stopped"), (True, "confirmed")):
            response = self.client.post(url, {"agrees": agrees}, content_type="application/json", secure=True)
            self.assertEqual(response.json()["status"], status)
        self.assertEqual(self.client.get(reverse("parent-page", args=["wrong"]), secure=True).status_code, 404)

    def test_a_new_address_ends_the_old_link(self):
        contact = ParentContact.objects.create(student=self.student, name="Nomsa", email="nomsa@example.test")
        parent_contacts.set_parent(self.student, "Nomsa", "right@example.test")
        self.assertEqual(self.client.get(reverse("parent-page", args=[contact.token]), secure=True).status_code, 404)

    def test_staff_cannot_agree_for_a_parent(self):
        contact = self.agree(self.student, "nomsa@example.test")
        self.client.force_login(get_user_model().objects.create_superuser("boss", "boss@example.test", "x"))
        url = reverse("admin:content_parentcontact_change", args=[contact.pk])
        self.client.post(url, {"name": "Nomsa", "email": "new@example.test"}, secure=True)
        contact.refresh_from_db()
        self.assertEqual((contact.email, contact.status, contact.confirmed_at), ("new@example.test", "waiting", None))
        example = self.client.get(reverse("admin:content_parentcontact_example", args=[contact.pk]), secure=True)
        self.assertTrue(example.content.startswith(b"%PDF"))
        self.assertFalse(ProgressReport.objects.exists())

    def test_staff_without_permission_cannot_open_a_report(self):
        contact = self.agree(self.student, "nomsa@example.test")
        report = ProgressReport.objects.create(
            student=self.student, period_start=FIRST, figures=report_figures(self.student, FIRST)
        )
        self.client.force_login(get_user_model().objects.create_user("clerk", is_staff=True))
        for name, pk in (("parentcontact_example", contact.pk), ("progressreport_pdf", report.pk)):
            self.assertEqual(self.client.get(reverse(f"admin:content_{name}", args=[pk]), secure=True).status_code, 403)


class StudentSideTests(Clock):
    def api(self, method, name, data=None, *, email="new@example.test", args=(), **metadata):
        payload = {
            "id": str(uuid.uuid5(uuid.NAMESPACE_DNS, email.split("@")[0])),
            "email": email,
            "email_confirmed_at": "2026-12-01T00:00:00Z",
            "user_metadata": {**REGISTRATION, **metadata},
        }
        client = APIClient()
        client.credentials(HTTP_AUTHORIZATION="Bearer synthetic")
        with patch.object(SupabaseStudentAuthentication, "_validate_token", return_value=payload):
            return getattr(client, method)(reverse(name, args=args), data, format="json", secure=True)

    def test_a_learner_under_18_is_not_registered_without_a_parent_and_an_adult_is(self):
        for change in (
            {"parent_email": ""},
            {"parent_email": "not an address"},
            {"parent_email": "New@example.test"},  # Their own.
            {"parent_name": ""},
            {"is_adult": None},
            {"is_adult": "true", "parent_email": ""},
        ):
            with self.subTest(change=change):
                self.assertEqual(self.api("get", "student-parent", **change).status_code, 403)
        self.assertFalse(ParentContact.objects.exists())
        self.assertEqual(self.api("get", "student-parent").data["status"], "waiting")
        adult = self.api(
            "get", "student-parent", email="adult@example.test", is_adult=True, parent_name="", parent_email=""
        )
        self.assertEqual((adult.data["is_adult"], adult.data["status"]), (True, "none"))
        self.assertEqual(ParentContact.objects.count(), 1)

    def test_an_existing_student_answers_later_and_the_first_answer_stays(self):
        StudentRecord.objects.update(is_adult=None)
        old = {"email": "lerato@example.test"}
        self.assertIsNone(self.api("get", "student-parent", is_adult=None, **old).data["is_adult"])
        self.assertEqual(self.api("get", "student-parent", **old).data["email"], REGISTRATION["parent_email"])
        # Editing the sign-in account afterwards changes nothing here.
        later = self.api("get", "student-parent", is_adult=True, parent_email="me2@example.test", **old).data
        self.assertEqual((later["is_adult"], later["email"]), (False, REGISTRATION["parent_email"]))

    def test_a_learner_under_18_cannot_remove_or_replace_a_parent_who_agreed(self):
        self.agree(self.student, "nomsa@example.test")
        old = {"email": "lerato@example.test"}
        body = {"name": "Friend", "email": "friend@example.test"}
        self.assertEqual(self.api("put", "student-parent", body, **old).status_code, 409)
        self.assertEqual(self.api("delete", "student-parent", **old).status_code, 409)
        self.assertFalse(self.api("get", "student-parent", **old).data["can_change"])
        StudentRecord.objects.update(is_adult=True)
        self.assertEqual(self.api("delete", "student-parent", **old).data["status"], "none")

    def test_the_form_cannot_be_used_to_mail_many_strangers(self):
        answers = [
            self.api("put", "student-parent", {"name": "Someone", "email": f"s{n}@example.test"}).status_code
            for n in range(6)
        ]
        self.assertEqual(answers, [200, 200, 200, 200, 409, 409])

    def test_a_parent_who_stopped_is_not_asked_again_by_the_student(self):
        contact = self.agree(self.student, "nomsa@example.test")
        parent_contacts.answer(contact, agrees=False)
        with self.assertRaises(parent_contacts.ParentContactError):
            parent_contacts.set_parent(self.student, "Nomsa", "NOMSA@example.test")

    def test_a_day_on_the_website_is_noted_once_and_a_refused_page_is_not(self):
        self.api("get", "student-parent", email="lerato@example.test")
        self.api("get", "student-number", email="lerato@example.test")
        self.api("get", "student-lesson", email="lerato@example.test", args=["algebra", "missing"])
        cache.clear()
        self.api("get", "student-number", email="lerato@example.test")
        self.assertEqual(
            list(StudentActivity.objects.filter(student=self.student).values_list("kind", "item")), [("visit", "")]
        )
