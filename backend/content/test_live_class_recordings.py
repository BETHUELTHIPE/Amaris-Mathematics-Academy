"""Live classes are recorded by the tutor and kept in private S3. No live S3 or email."""

import uuid
from datetime import timedelta
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from botocore.exceptions import ClientError
from django.contrib.auth import get_user_model
from django.core import mail
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from rest_framework.test import APIClient

from amaris_cms.storage import HomeworkPrimaryS3Storage
from content.models import LiveClassBooking, LiveClassRecording, TutorAvailabilitySlot
from content.services.live_class_requests import RequestError
from content.services.live_classes import PaymentSecurityError, create_live_class_checkout
from content.tasks import remind_tutors_to_upload_recordings
from content.test_live_class_requests import ask, at, make_student, make_tutor, principal

SIZE = 300 * 1024 * 1024
AWS = {"AWS_ACCESS_KEY_ID": "test", "AWS_SECRET_ACCESS_KEY": "test"}


class FakeObject:
    """What S3 says about the stored file."""

    size: int | None = None

    def __init__(self, key):
        self.key = key

    @property
    def content_length(self):
        if self.size is None:
            raise ClientError({"Error": {"Code": "404"}}, "HeadObject")
        return self.size


@override_settings(LIVE_CLASS_RECORDING_ENABLED=True, SECURE_SSL_REDIRECT=False)
class LiveClassRecordingTests(TestCase):
    def setUp(self):
        self.tutor, self.student = make_tutor("thabo"), make_student("ayanda")
        storage = HomeworkPrimaryS3Storage(
            bucket_name="recordings-test",
            region_name="eu-north-1",
            endpoint_url="https://s3.eu-north-1.amazonaws.com",
            addressing_style="virtual",
            signature_version="s3v4",
            querystring_auth=True,
            querystring_expire=4 * 60 * 60,
        )
        for patcher in (
            patch.dict("os.environ", AWS),
            patch("content.services.live_class_recordings.storages", {"live_class_recordings": storage}),
            patch.object(FakeObject, "size", SIZE),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)
        storage.bucket.Object = FakeObject
        self.api = APIClient()
        self.api.force_authenticate(self.tutor)

    def book(self, starts_in=-timedelta(hours=2), *, student=None, tutor=None, agreed=True, **changes):
        now = timezone.now()
        slot = TutorAvailabilitySlot.objects.create(
            tutor=tutor or self.tutor,
            programme="caps",
            subject="mathematics",
            level="Grade 12",
            starts_at=now + starts_in,
            ends_at=now + starts_in + timedelta(hours=1),
            zoom_join_url="https://zoom.us/j/12345678901",
        )
        key = uuid.uuid4().hex
        values = {
            "status": "confirmed",
            "gateway_verified_at": now,
            "recording_agreed_at": now if agreed else None,
            **changes,
        }
        return LiveClassBooking.objects.create(
            reference=f"LCB-{key}",
            idempotency_key=key,
            student=student or self.student,
            slot=slot,
            programme="caps",
            subject="mathematics",
            level="Grade 12",
            topic="Calculus",
            **values,
        )

    def start(self, booking, filename="video1234.mp4", size=SIZE):
        url = reverse("tutor-class-recording-upload", args=[booking.reference])
        return self.api.post(url, {"filename": filename, "size": size}, format="json")

    def one(self, recording_id, booking):
        return reverse("tutor-class-recording", args=[booking.reference, recording_id])

    # Agreement

    def test_student_must_agree_before_booking(self):
        with self.assertRaisesMessage(RequestError, "Agree to the class being recorded"):
            ask(self.student, at(2, 10), tutor=self.tutor)
        booking = ask(self.student, at(2, 10), tutor=self.tutor, recording_agreed=True)
        self.assertIsNotNone(booking.recording_agreed_at)

    def test_student_must_agree_before_paying_for_a_published_time(self):
        slot = self.book(timedelta(days=1), status="cancelled").slot
        LiveClassBooking.objects.all().delete()
        values = {"student": self.student, "slot": slot, "topic": "Calculus", "idempotency_key": "a" * 32}
        with self.assertRaisesMessage(PaymentSecurityError, "Agree to the class being recorded"):
            create_live_class_checkout(**values)
        create_live_class_checkout(**values, recording_agreed=True)
        self.assertIsNotNone(LiveClassBooking.objects.get().recording_agreed_at)

    @override_settings(LIVE_CLASS_RECORDING_ENABLED=False)
    def test_nothing_changes_while_recording_is_off(self):
        booking = ask(self.student, at(2, 10), tutor=self.tutor, recording_agreed=True)
        self.assertIsNone(booking.recording_agreed_at)
        self.assertEqual(self.start(self.book()).status_code, 400)
        self.assertEqual(remind_tutors_to_upload_recordings(), 0)

    # Uploading

    def test_tutor_uploads_a_video_that_its_student_can_then_watch(self):
        booking = self.book()
        started = self.start(booking)
        self.assertEqual(started.status_code, 201)
        recording = LiveClassRecording.objects.get()
        self.assertRegex(recording.s3_key, rf"^live-class-recordings/\d{{4}}/\d{{2}}/{booking.reference}/.+\.mp4$")
        self.assertEqual(self.watch(recording, self.student).status_code, 404)

        finished = self.api.post(self.one(recording.pk, booking))
        self.assertEqual((finished.status_code, finished.json()["id"]), (200, recording.pk))
        self.assertEqual(self.watch(recording, self.student).status_code, 200)

    def test_the_upload_address_accepts_only_this_encrypted_file(self):
        body = self.start(self.book()).json()
        url = urlsplit(body["url"])
        self.assertEqual(url.hostname, "recordings-test.s3.eu-north-1.amazonaws.com")
        signed = parse_qs(url.query)["X-Amz-SignedHeaders"][0].split(";")
        self.assertEqual(
            set(signed) - {"host", "content-length"},
            {header.lower() for header in body["headers"]},
            "CORS and signature",
        )
        self.assertIn("content-length", signed)
        self.assertNotIn("checksum", url.query)
        self.assertEqual(body["headers"]["x-amz-server-side-encryption"], "AES256")

    def test_uploads_are_refused_for_the_wrong_class(self):
        refused = {
            "another tutor": self.book(tutor=make_tutor("lerato")),
            "not started": self.book(timedelta(hours=2)),
            "not paid": self.book(status="pending_payment", gateway_verified_at=None),
            "did not agree": self.book(agreed=False),
        }
        for reason, booking in refused.items():
            self.assertEqual(self.start(booking).status_code, 400, reason)

    def test_uploads_are_refused_for_the_wrong_file(self):
        booking = self.book()
        for filename, size in (("notes.pdf", SIZE), ("audio.m4a", SIZE), ("a.mp4", 0), ("a.mp4", 5 * 1024**3)):
            self.assertEqual(self.start(booking, filename, size).status_code, 400, filename)

    def test_an_unfinished_or_incomplete_video_is_not_published(self):
        booking = self.book()
        recording_id = self.start(booking).json()["id"]
        for size in (None, SIZE - 1):
            with patch.object(FakeObject, "size", size):
                self.assertEqual(self.api.post(self.one(recording_id, booking)).status_code, 400)
        self.assertIsNone(LiveClassRecording.objects.get().saved_at)

    def test_tutor_can_take_back_a_wrong_video(self):
        recording = self.saved()
        self.assertEqual(self.api.delete(self.one(recording.pk, recording.booking)).status_code, 200)
        self.assertEqual(self.watch(recording, self.student).status_code, 404)
        self.assertEqual(self.api.get(self.one(recording.pk, recording.booking)).status_code, 404)
        self.assertTrue(LiveClassRecording.objects.filter(pk=recording.pk).exists())

    # Reminders

    def test_tutor_is_reminded_three_times_until_the_video_is_there(self):
        booking = self.book()
        self.assertEqual([remind_tutors_to_upload_recordings() for _ in range(2)], [1, 0])
        self.assertEqual(mail.outbox[0].to, [self.tutor.email])
        self.assertIn("recording", mail.outbox[0].subject)
        for hours, sent in ((26, 1), (30, 0), (74, 1), (100, 0)):
            TutorAvailabilitySlot.objects.update(
                starts_at=timezone.now() - timedelta(hours=hours + 1), ends_at=timezone.now() - timedelta(hours=hours)
            )
            self.assertEqual(remind_tutors_to_upload_recordings(), sent, hours)
        booking.refresh_from_db()
        self.assertEqual(booking.recording_reminders, 3)

    def test_no_reminder_when_there_is_nothing_to_upload(self):
        self.saved()
        self.book(agreed=False)
        self.book(timedelta(minutes=-30))
        self.book(status="cancelled")
        self.assertEqual(remind_tutors_to_upload_recordings(), 0)

    # Watching

    def saved(self, **changes):
        booking = self.book()
        values = {"saved_at": timezone.now(), "s3_key": f"live-class-recordings/{uuid.uuid4().hex}.mp4", **changes}
        return LiveClassRecording.objects.create(booking=booking, size_bytes=SIZE, **values)

    def watch(self, recording, student):
        client = APIClient()
        client.force_authenticate(principal(student))
        return client.get(reverse("student-class-recording", args=[recording.booking.reference, recording.pk]))

    def test_only_the_student_and_their_tutor_get_a_link(self):
        recording = self.saved()
        link = self.watch(recording, self.student).json()["url"]
        self.assertIn(recording.s3_key, link)
        self.assertIn("X-Amz-Expires=14400", link)
        self.assertEqual(self.watch(recording, make_student("sipho")).status_code, 404)
        self.assertEqual(self.api.get(self.one(recording.pk, recording.booking)).status_code, 200)
        self.api.force_authenticate(make_tutor("lerato"))
        self.assertEqual(self.api.get(self.one(recording.pk, recording.booking)).status_code, 404)

    def test_a_video_past_its_keeping_time_cannot_be_watched(self):
        recording = self.saved(saved_at=timezone.now() - timedelta(days=366))
        self.assertEqual(self.watch(recording, self.student).status_code, 404)

    def test_student_booking_and_tutor_dashboard_list_the_video(self):
        recording = self.saved()
        client = APIClient()
        client.force_authenticate(principal(self.student))
        body = client.get(f"/api/v1/student/live-classes/bookings/{recording.booking.reference}/").json()
        self.assertEqual([row["id"] for row in body["recordings"]], [recording.pk])
        self.assertTrue(body["will_be_recorded"])
        body = self.api.get(reverse("tutor-dashboard")).json()
        self.assertEqual(body["bookings"][0]["recordings"][0]["id"], recording.pk)
        self.assertTrue(body["bookings"][0]["recording_upload"])
        self.assertTrue(body["recording_enabled"])

    def test_only_super_admins_open_the_recordings_folder(self):
        recording = self.saved(hidden_at=timezone.now())
        listing = reverse("admin:content_liveclassrecording_changelist")
        watch = reverse("admin:content_liveclassrecording_watch", args=[recording.pk])
        users = get_user_model().objects
        self.client.force_login(users.create_user("staff", is_staff=True))
        self.assertEqual({self.client.get(url).status_code for url in (listing, watch)}, {403})
        self.client.force_login(users.create_superuser("owner", "owner@example.test"))
        self.assertContains(self.client.get(listing), watch)
        self.assertIn(recording.s3_key, self.client.get(watch).url)
        bookings = reverse("admin:content_liveclassbooking_changelist")
        self.assertContains(self.client.get(bookings, {"recording": "saved"}), recording.booking.reference)
        self.assertNotContains(self.client.get(bookings, {"recording": "problem"}), recording.booking.reference)
