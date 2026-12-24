"""The Zoom link must reach the student who paid, stay current and stay private. No live Zoom or email."""

from datetime import timedelta
from importlib import import_module
from unittest.mock import patch

from django.apps import apps
from django.core import mail
from django.test import SimpleTestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from content.admin import TutorAvailabilitySlotAdminForm
from content.models import LiveClassBooking, TutorAvailabilitySlot
from content.services.live_class_requests import answer_request
from content.services.zoom_links import HOST_LINK, NOT_A_ZOOM_LINK, zoom_link_problem
from content.tasks import deliver_changed_zoom_links, deliver_live_class_confirmation
from content.test_live_class_requests import ZOOM, BookingTestCase, ask, at

NEW = "https://us05web.zoom.us/j/98765432101?pwd=another"
Status = LiveClassBooking.Status


class ZoomLinkCheckTests(SimpleTestCase):
    def test_only_links_a_student_can_join_with_are_accepted(self):
        for link in (
            ZOOM,
            "https://zoom.us/j/12345678901",
            "https://academy.zoom.us/my/thabo.maths?pwd=x",
            "https://zoom.us/w/12345678901?tk=x",
            "https://us05web.zoom.us/j/123456789?pwd=x#success",
        ):
            self.assertEqual(zoom_link_problem(link), "", link)
        for link in (
            "http://zoom.us/j/12345678901",
            "https://example.test/j/12345678901",
            "https://zoom.us.example.test/j/12345678901",
            "https://notzoom.us/j/12345678901",
            "https://zoom.us@example.test/j/12345678901",
            "https://zoom.us/j/12345",
            "https://zoom.us/",
            "https://zoom.us/meeting/schedule",
            "https://zoom.us:abc/j/12345678901",
            "https://[zoom.us/j/12345678901",
        ):
            self.assertEqual(zoom_link_problem(link), NOT_A_ZOOM_LINK, link)
        for link in ("https://us05web.zoom.us/s/12345678901", "https://zoom.us/j/12345678901?zak=secret"):
            self.assertEqual(zoom_link_problem(link), HOST_LINK, link)


class StudentZoomLinkTests(BookingTestCase):
    """Reuses the tutors, students and sign-in helpers of the booking tests."""

    def accepted(self, days=2):
        booking = ask(self.student, at(days, 19), tutor=self.thabo)
        answer_request(tutor=self.thabo, reference=booking.reference, accept=True, zoom_join_url=ZOOM)
        booking.refresh_from_db()
        return booking

    def paid(self):
        booking = self.accepted()
        now = timezone.now()
        booking.status = Status.CONFIRMED
        booking.paid_at = booking.gateway_verified_at = now
        booking.tutor_confirmation_sent_at = booking.admin_confirmation_sent_at = now
        booking.invoice_number = f"INV-{booking.reference}"
        booking.save()
        with patch("content.tasks.archive_invoice_pdf", return_value=b"%PDF"):
            self.assertEqual(deliver_live_class_confirmation.run(), 1)
        booking.refresh_from_db()
        return booking

    def change(self, booking, link, tutor=None):
        route = reverse("tutor-booking-zoom-link", args=[booking.reference])
        return self.as_tutor("patch", route, {"zoom_join_url": link}, tutor)

    def upcoming(self, student=None):
        return self.as_student("get", reverse("student-upcoming-classes"), student=student)

    def test_accepting_needs_a_real_zoom_link(self):
        booking = ask(self.student, at(2, 19), tutor=self.thabo)
        for link in ("", "https://meet.example.test/abc", "https://zoom.us/s/12345678901"):
            self.assertEqual(self.answer(booking, accept=True, zoom_join_url=link).status_code, 400)
        booking.refresh_from_db()
        self.assertEqual(booking.status, Status.REQUESTED)

    def test_link_is_in_the_email_and_dashboard_of_the_paid_student_only(self):
        booking = self.accepted()
        row = self.upcoming().data[0]
        self.assertEqual((row["reference"], row["zoom_join_url"]), (booking.reference, ""))
        LiveClassBooking.objects.filter(pk=booking.pk).update(status=Status.CANCELLED)
        self.assertEqual(self.upcoming().data, [])

        booking = self.paid()
        message = mail.outbox[-1]
        self.assertEqual(message.to, [self.student.email])
        self.assertIn(ZOOM, message.body)
        self.assertIn(f'<a href="{ZOOM}"', message.alternatives[0][0])
        response = self.upcoming()
        self.assertEqual(response.data[0]["zoom_join_url"], ZOOM)
        self.assertEqual(response["Cache-Control"], "private, no-store")
        self.assertEqual(self.upcoming(self.other).data, [])
        self.assertIn(self.client.get(reverse("student-upcoming-classes"), secure=True).status_code, (401, 403))

        LiveClassBooking.objects.filter(pk=booking.pk).update(gateway_verified_at=None)
        self.assertEqual(self.upcoming().data[0]["zoom_join_url"], "")

    def test_finished_class_leaves_the_dashboard(self):
        booking = self.paid()
        now = timezone.now()
        slots = TutorAvailabilitySlot.objects.filter(pk=booking.slot_id)
        slots.update(starts_at=now - timedelta(minutes=30), ends_at=now + timedelta(minutes=30))
        self.assertEqual(self.upcoming().data[0]["zoom_join_url"], ZOOM)
        slots.update(ends_at=now)
        self.assertEqual(self.upcoming().data, [])
        self.assertEqual(self.change(booking, NEW).status_code, 400)

    def test_new_link_replaces_the_old_one_and_is_emailed_once(self):
        booking = self.paid()
        mail.outbox.clear()
        self.assertEqual(deliver_changed_zoom_links.run(), 0)
        self.assertEqual(self.change(booking, NEW).status_code, 200)
        self.assertEqual(self.upcoming().data[0]["zoom_join_url"], NEW)
        self.assertEqual(deliver_changed_zoom_links.run(), 1)
        self.assertEqual(deliver_changed_zoom_links.run(), 0)
        self.assertEqual([(m.to, m.bcc) for m in mail.outbox], [([self.student.email], [self.thabo.email])])
        self.assertIn(NEW, mail.outbox[0].body)
        self.assertNotIn(ZOOM, mail.outbox[0].body)

    def test_failed_email_is_sent_again(self):
        booking = self.paid()
        self.change(booking, NEW)
        mail.outbox.clear()
        with patch("content.tasks._send_live_class_message", side_effect=OSError), self.assertRaises(OSError):
            deliver_changed_zoom_links.run()
        self.assertEqual(deliver_changed_zoom_links.run(), 1)

    def test_link_changed_before_payment_waits_for_the_confirmation(self):
        booking = self.accepted()
        self.assertEqual(self.change(booking, NEW).status_code, 200)
        self.assertEqual(deliver_changed_zoom_links.run(), 0)
        booking.slot.refresh_from_db()
        self.assertEqual(booking.slot.zoom_join_url, NEW)

    def test_only_the_tutor_of_a_live_booking_can_change_its_link(self):
        waiting = ask(self.other, at(3, 19), tutor=self.thabo)
        self.assertEqual(self.change(waiting, NEW).status_code, 400)
        booking = self.paid()
        self.assertEqual(self.change(booking, NEW, self.lerato).status_code, 404)
        self.assertEqual(self.change(booking, "https://example.test/j/12345678901").status_code, 400)
        booking.slot.refresh_from_db()
        self.assertEqual(booking.slot.zoom_join_url, ZOOM)

    def test_admin_cannot_break_or_remove_the_link_of_a_booked_class(self):
        slot = self.paid().slot
        data = {
            "tutor": slot.tutor_id,
            "programme": slot.programme,
            "subject": slot.subject,
            "level": slot.level,
            "starts_at": timezone.localtime(slot.starts_at).strftime("%Y-%m-%d %H:%M:%S"),
            "duration_hours": 1,
            "is_active": "on",
        }
        for link, valid in (("", False), ("https://example.test/x", False), (ZOOM, True), (NEW, True)):
            form = TutorAvailabilitySlotAdminForm({**data, "zoom_join_url": link}, instance=slot)
            self.assertEqual(form.is_valid(), valid, form.errors)
        form.save()
        self.assertEqual(deliver_changed_zoom_links.run(), 1)

    def test_release_does_not_email_students_who_already_have_their_link(self):
        booking = self.paid()
        LiveClassBooking.objects.update(zoom_link_sent="")
        self.assertEqual(deliver_changed_zoom_links.run(), 0)
        import_module("content.migrations.0060_live_class_zoom_link_sent").record_links_already_sent(apps, None)
        booking.refresh_from_db()
        self.assertEqual(booking.zoom_link_sent, ZOOM)

    def test_slot_with_an_old_wrong_link_can_be_paused_but_not_published(self):
        slot = TutorAvailabilitySlot.objects.create(
            tutor=self.thabo,
            programme="caps",
            subject="mathematics",
            level="Grade 12",
            starts_at=at(5, 9),
            ends_at=at(5, 10),
            zoom_join_url="https://example.test/old",
        )
        route = reverse("tutor-slot-update", args=[slot.pk])
        self.assertEqual(self.as_tutor("patch", route, {"is_active": True}).status_code, 400)
        self.assertEqual(self.as_tutor("patch", route, {"is_active": False}).status_code, 200)

    @override_settings(PUBLIC_SITE_URL="https://academy.example.test")
    def test_only_zoom_and_academy_links_are_clickable_in_emails(self):
        from content.services.official_letterhead import official_letterhead_html

        html = official_letterhead_html(
            heading="Class",
            body_lines=["Pay: https://academy.example.test/pay", 'Topic: https://bad.example.test/"><script>'],
        )
        self.assertIn('<a href="https://academy.example.test/pay"', html)
        self.assertNotIn('<a href="https://bad', html)
        self.assertNotIn("<script>", html)
