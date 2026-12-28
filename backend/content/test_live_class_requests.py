"""Students book any tutor for any time. No live Zoom, Supabase, PayFast or email."""

import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from email import message_from_bytes
from unittest.mock import Mock, patch

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group, Permission
from django.core import mail
from django.core.files.storage import storages
from django.db import connection, connections
from django.test import TestCase, TransactionTestCase, override_settings, skipUnlessDBFeature
from django.urls import reverse
from django.utils import timezone
from rest_framework.test import APIClient

from content.authentication import SupabaseStudentAuthentication, SupabaseStudentPrincipal
from content.models import BookingAdminEmail, LiveClassBooking, StudentRecord, TutorAvailabilitySlot
from content.services.live_class_requests import (
    MAX_WAITING_REQUESTS,
    RequestError,
    TutorBusy,
    answer_request,
    request_live_class,
)
from content.services.live_classes import (
    PaymentSecurityError,
    create_live_class_checkout,
    process_live_class_notification,
)
from content.tasks import deliver_booking_admin_emails, deliver_live_class_requests, expire_live_class_holds

Status = LiveClassBooking.Status
ZOOM = "https://us05web.zoom.us/j/123456789?pwd=synthetic"


def make_tutor(name):
    tutor = get_user_model().objects.create_user(
        username=name, email=f"{name}@example.test", first_name=name.title(), last_name="Tutor"
    )
    tutor.groups.add(Group.objects.get_or_create(name="Tutors")[0])
    return tutor


def make_student(name):
    return StudentRecord.objects.create(
        supabase_user_id=uuid.uuid4(), email=f"{name}@example.test", first_name=name.title(), last_name="Learner"
    )


def principal(student, named=True):
    return SupabaseStudentPrincipal(student, str(student.supabase_user_id), student.email, named)


def at(days, hour, minute=0):
    return (timezone.localtime() + timedelta(days=days)).replace(hour=hour, minute=minute, second=0, microsecond=0)


def ask(student, starts_at, *, tutor=None, hours=1, key=None, **changes):
    values = {"programme": "caps", "subject": "mathematics", "level": "Grade 12", "topic": "Calculus", **changes}
    return request_live_class(
        student=student,
        tutor_id=tutor.pk if tutor else None,
        starts_at=starts_at,
        hours=hours,
        idempotency_key=key or uuid.uuid4().hex,
        **values,
    )


class BookingTestCase(TestCase):
    """Two tutors, two students and their signed-in requests."""

    def setUp(self):
        self.thabo = make_tutor("thabo")
        self.lerato = make_tutor("lerato")
        self.student = make_student("ayanda")
        self.other = make_student("sipho")
        self.client = APIClient()

    def as_student(self, method, route, data=None, student=None):
        self.client.force_authenticate(user=principal(student or self.student))
        try:
            return getattr(self.client, method)(route, data=data, format="json", secure=True)
        finally:
            self.client.force_authenticate(user=None)

    def as_tutor(self, method, route, data=None, tutor=None):
        payload = {
            "id": str(uuid.uuid4()),
            "email": (tutor or self.thabo).email,
            "email_confirmed_at": "2026-10-01T12:00:00Z",
        }
        with patch.object(SupabaseStudentAuthentication, "_validate_token", return_value=payload):
            return getattr(self.client, method)(
                route, data=data, format="json", secure=True, HTTP_AUTHORIZATION="Bearer synthetic"
            )

    def body(self, starts_at, **changes):
        return {
            "programme": "university",
            "subject": "mathematics",
            "level": "UNISA MAT2611",
            "topic": "Vector spaces",
            "starts_at": starts_at.isoformat(),
            "duration_hours": 2,
            "idempotency_key": uuid.uuid4().hex,
            **changes,
        }

    def answer(self, booking, tutor=None, **data):
        return self.as_tutor("post", reverse("tutor-booking-answer", args=[booking.reference]), data, tutor)


class LiveClassRequestTests(BookingTestCase):
    def test_any_day_and_any_hour_can_be_booked_without_a_published_slot(self):
        for days in range(2, 9):
            for hour in (2, 9, 23):
                with self.subTest(days=days, hour=hour):
                    booking = ask(make_student(f"s{days}-{hour}"), at(days, hour), tutor=self.thabo)
                    self.assertEqual(booking.status, Status.REQUESTED)

    def test_student_books_and_tutor_sees_it_without_contact_details(self):
        tutors = self.as_student("get", reverse("live-class-requests"))
        self.assertEqual([row["name"] for row in tutors.data], ["Lerato Tutor", "Thabo Tutor"])
        start = at(2, 22)
        result = self.as_student("post", reverse("live-class-requests"), self.body(start, tutor_id=self.thabo.pk))
        self.assertEqual(result.status_code, 201, result.data)
        booking = LiveClassBooking.objects.get(reference=result.data["booking_reference"])
        self.assertEqual((booking.status, str(booking.amount)), (Status.REQUESTED, "500.00"))

        dashboard = self.as_tutor("get", reverse("tutor-dashboard")).data
        self.assertEqual(dashboard["slots"], [])
        row = dashboard["bookings"][0]
        self.assertEqual((row["student_first_name"], row["student_email"], row["student_name"]), ("Ayanda", "", ""))
        self.assertEqual(row["answer_due"], booking.hold_expires_at)
        # The held time is not offered to anyone else.
        self.assertEqual(self.client.get(reverse("live-class-slots"), secure=True).data, [])

    def test_incomplete_profile_and_visitors_cannot_book(self):
        self.assertEqual(
            self.client.post(
                reverse("live-class-requests"), self.body(at(2, 9)), format="json", secure=True
            ).status_code,
            401,
        )
        self.client.force_authenticate(user=principal(self.student, named=False))
        result = self.client.post(reverse("live-class-requests"), self.body(at(2, 9)), format="json", secure=True)
        self.assertEqual(result.status_code, 400)

    def test_second_student_is_told_the_tutor_is_booked_and_offered_free_times(self):
        start = at(2, 17)
        ask(self.student, start, tutor=self.thabo, hours=2)
        for offset in (-1, 0, 1):
            result = self.as_student(
                "post",
                reverse("live-class-requests"),
                self.body(start + timedelta(hours=offset), tutor_id=self.thabo.pk),
                self.other,
            )
            self.assertEqual(result.status_code, 409)
        self.assertIn("Thabo Tutor is already booked for this time", result.data["detail"])
        self.assertEqual(result.data["free_tutors"], [{"id": self.lerato.pk, "name": "Lerato Tutor"}])
        times = result.data["suggested_times"]
        self.assertGreaterEqual(len(times), 3)
        # Day and night choices are both offered, and every one can really be booked.
        self.assertEqual({6 <= timezone.localtime(value).hour < 18 for value in times}, {True, False})
        for index, value in enumerate(times):
            with self.subTest(value=value):
                booking = ask(make_student(f"next{index}"), value, tutor=self.thabo, hours=2)
                LiveClassBooking.objects.filter(pk=booking.pk).update(status=Status.CANCELLED)

    def test_classes_may_follow_each_other_directly(self):
        ask(self.student, at(2, 17), tutor=self.thabo)
        ask(self.other, at(2, 18), tutor=self.thabo)
        ask(self.other, at(2, 16), tutor=self.thabo)

    def test_any_tutor_goes_to_the_least_booked_free_tutor(self):
        ask(self.student, at(5, 9), tutor=self.thabo)
        self.assertEqual(ask(self.student, at(2, 9)).slot.tutor, self.lerato)
        self.assertEqual(ask(self.other, at(2, 9)).slot.tutor, self.thabo)
        with self.assertRaises(TutorBusy) as busy:
            ask(make_student("third"), at(2, 9))
        self.assertIn("All our tutors are booked", busy.exception.detail)
        self.assertTrue(busy.exception.suggested_times)

    def test_accepting_opens_payment_for_that_student_only(self):
        booking = ask(self.student, at(3, 1), tutor=self.thabo)
        self.assertEqual(self.answer(booking, self.lerato, accept=True, zoom_join_url=ZOOM).status_code, 404)
        self.assertEqual(self.answer(booking, accept=True).status_code, 400)
        self.assertEqual(self.answer(booking, accept=True, zoom_join_url=ZOOM).status_code, 200)
        booking.refresh_from_db()
        self.assertEqual(booking.status, Status.PENDING_PAYMENT)

        route = reverse("live-class-booking-status", args=[booking.reference])
        page = self.as_student("get", route).data
        self.assertEqual(page["payment_resumable_until"], booking.hold_expires_at)
        self.assertEqual(page["zoom_join_url"], "")
        with patch("content.services.payments._payfast_credentials", return_value=("1", "2", "3")):
            paid = self.as_student("post", reverse("live-class-checkout-resume", args=[booking.reference]))
            self.assertEqual(paid.status_code, 201, paid.data)
            # Someone else cannot take the accepted time, even after its hold ends.
            for _ in range(2):
                with self.assertRaises(PaymentSecurityError):
                    create_live_class_checkout(
                        student=self.other, slot=booking.slot, topic="Calculus", idempotency_key=uuid.uuid4().hex
                    )
                LiveClassBooking.objects.filter(pk=booking.pk).update(hold_expires_at=timezone.now())
        self.assertEqual(self.client.get(reverse("live-class-slots"), secure=True).data, [])
        self.assertEqual(self.answer(booking, accept=False, reason="Changed my mind").status_code, 400)

    def test_paying_for_an_accepted_request_confirms_it_and_shows_zoom(self):
        booking = ask(self.student, at(3, 1), tutor=self.thabo)
        self.answer(booking, accept=True, zoom_join_url=ZOOM)
        payload = {
            "m_payment_id": booking.reference,
            "pf_payment_id": "synthetic-payment",
            "payment_status": "COMPLETE",
            "amount_gross": "250.00",
            "custom_str1": str(self.student.supabase_user_id),
            "custom_str2": booking.reference,
        }
        gateway = Mock(verify_notification=Mock(return_value=True))
        self.assertEqual(process_live_class_notification(payload, gateway=gateway).payment_status, Status.CONFIRMED)
        page = self.as_student("get", reverse("live-class-booking-status", args=[booking.reference])).data
        self.assertEqual((page["status"], page["zoom_join_url"]), ("confirmed", ZOOM))
        with self.assertRaises(TutorBusy):
            ask(self.other, at(3, 1), tutor=self.thabo)

    def test_declining_needs_a_reason_and_frees_the_time(self):
        start = at(3, 10)
        booking = ask(self.student, start, tutor=self.thabo)
        self.assertEqual(self.answer(booking, accept=False, reason="  ").status_code, 400)
        self.assertEqual(self.answer(booking, accept=False, reason="I teach another class then.").status_code, 200)
        page = self.as_student("get", reverse("live-class-booking-status", args=[booking.reference])).data
        self.assertEqual((page["status"], page["decline_reason"]), ("declined", "I teach another class then."))
        notice = self.as_student("get", reverse("student-notifications")).data[0]
        self.assertIn("I teach another class then.", notice["message"])
        self.assertEqual(ask(self.other, start, tutor=self.thabo).status, Status.REQUESTED)

    def test_unanswered_request_ends_and_frees_the_time(self):
        start = at(3, 10)
        booking = ask(self.student, start, tutor=self.thabo)
        LiveClassBooking.objects.filter(pk=booking.pk).update(hold_expires_at=timezone.now())
        with self.assertRaises(RequestError):
            answer_request(tutor=self.thabo, reference=booking.reference, accept=True, zoom_join_url=ZOOM)
        # Free at once, before the cleanup job runs.
        ask(self.other, start, tutor=self.thabo)
        self.assertEqual(expire_live_class_holds.run(), 1)
        page = self.as_student("get", reverse("live-class-booking-status", args=[booking.reference])).data
        self.assertTrue(page["tutor_unanswered"])

    def test_requests_and_published_slots_never_overlap(self):
        start = at(4, 12)
        slot = TutorAvailabilitySlot.objects.create(
            tutor=self.thabo,
            programme="caps",
            subject="mathematics",
            level="Grade 12",
            starts_at=start,
            ends_at=start + timedelta(hours=2),
            zoom_join_url=ZOOM,
        )
        self.assertEqual(len(self.client.get(reverse("live-class-slots"), secure=True).data), 1)
        ask(self.student, start + timedelta(hours=1), tutor=self.thabo)
        self.assertEqual(self.client.get(reverse("live-class-slots"), secure=True).data, [])
        with self.assertRaisesRegex(PaymentSecurityError, "already booked"):
            create_live_class_checkout(
                student=self.other, slot=slot, topic="Calculus", idempotency_key=uuid.uuid4().hex
            )
        published = self.as_tutor(
            "post",
            reverse("tutor-slot-create"),
            {
                "programme": "caps",
                "subject": "mathematics",
                "level": "Grade 12",
                "starts_at": (start + timedelta(hours=2)).isoformat(),
                "duration_hours": 1,
                "zoom_join_url": ZOOM,
            },
        )
        self.assertEqual(published.status_code, 201)
        ask(self.student, at(5, 12), tutor=self.thabo)
        clash = self.as_tutor(
            "post",
            reverse("tutor-slot-create"),
            {
                "programme": "caps",
                "subject": "mathematics",
                "level": "Grade 12",
                "starts_at": at(5, 12).isoformat(),
                "duration_hours": 1,
                "zoom_join_url": ZOOM,
            },
        )
        self.assertEqual(clash.status_code, 400)

    def test_too_soon_too_far_and_too_many_waiting(self):
        for start in (timezone.now() + timedelta(minutes=30), timezone.now() + timedelta(days=400)):
            with self.assertRaises(RequestError):
                ask(self.student, start, tutor=self.thabo)
        for index in range(MAX_WAITING_REQUESTS):
            ask(self.student, at(2 + index, 9), tutor=self.thabo)
        with self.assertRaisesRegex(RequestError, "waiting for a tutor's answer"):
            ask(self.student, at(20, 9), tutor=self.thabo)
        ask(self.other, at(20, 9), tutor=self.thabo)

    def test_all_of_the_last_day_on_the_form_can_be_booked(self):
        ask(self.student, at(365, 23), tutor=self.thabo)
        with self.assertRaisesRegex(RequestError, "within the next 12 months"):
            ask(self.student, at(366, 0), tutor=self.thabo)

    def test_sending_the_same_form_twice_makes_one_booking(self):
        first = ask(self.student, at(2, 9), key="same-form-key")
        self.assertEqual(ask(self.student, at(2, 9), key="same-form-key"), first)
        with self.assertRaises(RequestError):
            ask(self.student, at(2, 10), key="same-form-key")
        with self.assertRaises(RequestError):
            ask(self.other, at(2, 9), key="same-form-key")

    @override_settings(PUBLIC_SITE_URL="https://academy.example.test")
    def test_emails_tell_the_tutor_then_the_student(self):
        accepted = ask(self.student, at(2, 19), tutor=self.thabo)
        declined = ask(self.other, at(2, 21), tutor=self.lerato)
        self.assertEqual(deliver_live_class_requests.run(), 2)
        message = next(item for item in mail.outbox if item.to == [self.thabo.email])
        self.assertTrue(message.subject.startswith("You have been booked: "))
        self.assertIn("at 19:00", message.subject)
        self.assertIn("https://academy.example.test/tutor/dashboard#requests", message.body)
        self.assertNotIn(self.student.email, message.body)
        self.assertEqual(deliver_live_class_requests.run(), 0)

        mail.outbox.clear()
        answer_request(tutor=self.thabo, reference=accepted.reference, accept=True, zoom_join_url=ZOOM)
        answer_request(tutor=self.lerato, reference=declined.reference, accept=False, reason="I am on leave.")
        self.assertEqual(deliver_live_class_requests.run(), 2)
        bodies = {item.to[0]: item.body for item in mail.outbox}
        self.assertIn(f"confirmation?reference={accepted.reference}", bodies[self.student.email])
        self.assertNotIn(ZOOM, bodies[self.student.email])
        self.assertIn("Reason: I am on leave.", bodies[self.other.email])
        self.assertEqual(deliver_live_class_requests.run(), 0)

    def test_student_is_told_when_the_tutor_never_answered(self):
        booking = ask(self.student, at(2, 19), tutor=self.thabo)
        LiveClassBooking.objects.filter(pk=booking.pk).update(hold_expires_at=timezone.now())
        expire_live_class_holds.run()
        self.assertEqual(deliver_live_class_requests.run(), 1)
        self.assertEqual(mail.outbox[0].to, [self.student.email])
        self.assertIn("did not answer in time", mail.outbox[0].body)

    def test_one_failing_inbox_does_not_block_the_rest(self):
        self.lerato.email = ""
        self.lerato.save()
        ask(self.student, at(2, 19), tutor=self.lerato)
        ask(self.student, at(2, 19), tutor=self.thabo)
        with self.assertRaises(OSError):
            deliver_live_class_requests.run()
        self.assertEqual([item.to for item in mail.outbox], [[self.thabo.email]])


class BookingAdminEmailTests(TestCase):
    def setUp(self):
        self.tutor = make_tutor("thabo")
        self.student = make_student("ayanda")
        self.boss = get_user_model().objects.create_superuser("boss", "boss@example.test", "synthetic")
        # Neither ordinary staff nor a disabled super admin may receive student details.
        get_user_model().objects.create_user("clerk", "clerk@example.test", is_staff=True)
        get_user_model().objects.create_superuser("former", "former@example.test", "synthetic", is_active=False)

    def answer(self, booking, **values):
        return answer_request(tutor=self.tutor, reference=booking.reference, **values)

    def test_super_admin_hears_about_every_step_once(self):
        accepted = ask(self.student, at(2, 19), tutor=self.tutor)
        declined = ask(self.student, at(3, 19), tutor=self.tutor)
        silent = ask(self.student, at(4, 19), tutor=self.tutor)
        self.answer(accepted, accept=True, zoom_join_url=ZOOM)
        self.answer(declined, accept=False, reason="I am on leave.")
        LiveClassBooking.objects.filter(pk=silent.pk).update(hold_expires_at=timezone.now())
        self.assertEqual(expire_live_class_holds.run(), 1)
        self.assertEqual(expire_live_class_holds.run(), 0)

        self.assertEqual(deliver_booking_admin_emails.run(), 6)
        self.assertEqual(deliver_booking_admin_emails.run(), 0)
        self.assertEqual({tuple(item.to) for item in mail.outbox}, {("boss@example.test",)})
        bodies = {(row.booking_id, row.event): row.body for row in BookingAdminEmail.objects.all()}
        self.assertEqual(
            set(bodies),
            {
                (accepted.pk, "booked"),
                (declined.pk, "booked"),
                (silent.pk, "booked"),
                (accepted.pk, "accepted"),
                (declined.pk, "declined"),
                (silent.pk, "unanswered"),
            },
        )
        body = bodies[declined.pk, "declined"]
        for detail in ("I am on leave.", "Ayanda Learner", self.student.email, "Thabo Tutor", self.tutor.email):
            self.assertIn(detail, body)
        self.assertIn("ACCEPTED", bodies[accepted.pk, "accepted"])

    def test_refused_booking_or_answer_writes_no_email(self):
        booking = ask(self.student, at(2, 19), tutor=self.tutor)
        with self.assertRaises(TutorBusy):
            ask(make_student("sipho"), at(2, 19), tutor=self.tutor)
        with self.assertRaises(RequestError):
            self.answer(booking, accept=False, reason="")
        self.assertEqual(BookingAdminEmail.objects.count(), 1)

    def test_copy_is_saved_after_sending_and_a_storage_failure_never_resends(self):
        booking = ask(self.student, at(2, 19), tutor=self.tutor)
        memory = {"booking_emails": {"BACKEND": "django.core.files.storage.InMemoryStorage"}}
        with override_settings(BOOKING_EMAIL_S3_BUCKET="private"):
            with self.assertRaises(OSError):
                deliver_booking_admin_emails.run()
            row = BookingAdminEmail.objects.get()
            self.assertIsNotNone(row.sent_at)
            self.assertIsNone(row.s3_saved_at)
            self.assertEqual(row.last_error, "OSError")
            with override_settings(STORAGES=memory):
                self.assertEqual(deliver_booking_admin_emails.run(), 1)
                row.refresh_from_db()
                saved = message_from_bytes(storages["booking_emails"].open(row.s3_key).read())
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(row.last_error, "")
        self.assertTrue(row.s3_key.startswith("booking-emails/") and row.s3_key.endswith("-booked.eml"))
        self.assertEqual(saved["To"], "boss@example.test")
        self.assertIn(booking.reference, saved.get_payload(0).get_payload(decode=True).decode())

    def test_only_super_admins_can_open_the_saved_emails_and_nobody_can_change_them(self):
        ask(self.student, at(2, 19), tutor=self.tutor)
        row = BookingAdminEmail.objects.get()
        pages = [
            reverse("admin:content_bookingadminemail_changelist"),
            reverse("admin:content_bookingadminemail_change", args=[row.pk]),
        ]
        clerk = get_user_model().objects.get(username="clerk")
        clerk.user_permissions.set(Permission.objects.filter(content_type__model="bookingadminemail"))
        for user, expected in ((clerk, 403), (self.boss, 200)):
            self.client.force_login(user)
            for page in pages:
                self.assertEqual(self.client.get(page, secure=True).status_code, expected)
        self.assertContains(self.client.get(pages[1], secure=True), "Ayanda Learner")
        self.assertEqual(self.client.post(pages[1], {"body": "changed"}, secure=True).status_code, 403)
        delete = reverse("admin:content_bookingadminemail_delete", args=[row.pk])
        self.assertEqual(self.client.post(delete, {"post": "yes"}, secure=True).status_code, 403)


@skipUnlessDBFeature("has_select_for_update")
class SimultaneousRequestTests(TransactionTestCase):
    def race(self, jobs):
        def run(job):
            try:
                return job().reference
            except TutorBusy:
                return "busy"
            finally:
                connections.close_all()

        with ThreadPoolExecutor(len(jobs)) as pool:
            return list(pool.map(run, jobs))

    def test_students_pressing_at_the_same_moment_get_one_booking(self):
        self.assertTrue(connection.features.has_select_for_update)
        tutor = make_tutor("thabo")
        students = [make_student(f"racer{index}") for index in range(8)]
        start = at(2, 20)
        # Overlapping starts, not only identical ones.
        results = self.race(
            [
                lambda s=student, i=index: ask(s, start + timedelta(minutes=30 * (i % 3)), tutor=tutor, hours=2)
                for index, student in enumerate(students)
            ]
        )
        self.assertEqual(results.count("busy"), 7)
        self.assertEqual(LiveClassBooking.objects.count(), 1)

    def test_one_form_sent_twice_at_once_makes_one_booking(self):
        make_tutor("thabo")
        make_tutor("lerato")
        student = make_student("double")
        results = self.race([lambda: ask(student, at(2, 20), key="double-press-key")] * 4)
        self.assertEqual(len(set(results)), 1)
        self.assertEqual(LiveClassBooking.objects.count(), 1)
