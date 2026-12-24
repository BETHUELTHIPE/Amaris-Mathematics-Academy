"""Live classes are recorded in Zoom and kept in private S3. No live Zoom, S3 or email."""

import io
import json
import uuid
from datetime import timedelta
from unittest.mock import patch
from urllib.error import HTTPError

from django.contrib.auth import get_user_model
from django.test import SimpleTestCase, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from rest_framework.test import APIClient

from content.models import LiveClassBooking, LiveClassRecording, TutorAvailabilitySlot
from content.services import live_class_recordings as service
from content.services import zoom as zoom_module
from content.services.live_class_requests import RequestError
from content.services.live_classes import PaymentSecurityError, create_live_class_checkout
from content.services.zoom import ZoomClient, ZoomError, meeting_id
from content.tasks import save_live_class_recordings, switch_on_live_class_recording
from content.test_live_class_requests import ask, at, make_student, make_tutor, principal

LINK = "https://us02web.zoom.us/j/12345678901?pwd=abc"
VIDEO = b"video" * 1000
ON = override_settings(LIVE_CLASS_RECORDING_ENABLED=True)


class FakeObject:
    def __init__(self, bucket, key):
        self.bucket, self.key = bucket, key

    def upload_fileobj(self, source, ExtraArgs, Config):
        self.bucket.files[self.key] = b"".join(iter(lambda: source.read(1024), b""))
        self.bucket.extra = ExtraArgs

    @property
    def content_length(self):
        return len(self.bucket.files[self.key])

    def delete(self):
        del self.bucket.files[self.key]


class FakeBucket:
    def __init__(self):
        self.files = {}

    @property
    def bucket(self):
        return self

    def Object(self, key):
        return FakeObject(self, key)


class FakeResponse(io.BytesIO):
    def __init__(self, body, length=None):
        super().__init__(body)
        self.headers = {"Content-Type": "video/mp4", "Content-Length": str(length or len(body))}


class FakeZoom:
    def __init__(self):
        self.meetings, self.set, self.trashed, self.broken = [], [], [], set()
        self.foreign = False

    def __call__(self):
        return self

    def set_recording(self, meeting, on):
        if self.foreign:
            raise ZoomError("This Zoom meeting is not in the academy's Zoom account.")
        self.set.append((meeting, on))
        return "host-1"

    def recordings(self, host, start, end):
        return self.meetings

    def trash_recording(self, meeting_uuid):
        self.trashed.append(meeting_uuid)

    def open_download(self, url):
        return FakeResponse(VIDEO, len(VIDEO) + 1 if url in self.broken else None)


@ON
class LiveClassRecordingTests(TestCase):
    def setUp(self):
        self.tutor, self.student = make_tutor("thabo"), make_student("ayanda")
        self.zoom, self.bucket = FakeZoom(), FakeBucket()
        for target, value in (
            ("content.services.live_class_recordings.ZoomClient", self.zoom),
            ("content.services.live_class_recordings.storages", {"live_class_recordings": self.bucket}),
        ):
            patcher = patch(target, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def book(self, starts_in, *, student=None, agreed=True, link=LINK, **changes):
        now = timezone.now()
        slot = TutorAvailabilitySlot.objects.create(
            tutor=self.tutor,
            programme="caps",
            subject="mathematics",
            level="Grade 12",
            starts_at=now + starts_in,
            ends_at=now + starts_in + timedelta(hours=1),
            zoom_join_url=link,
        )
        key = uuid.uuid4().hex
        return LiveClassBooking.objects.create(
            reference=f"LCB-{key}",
            idempotency_key=key,
            student=student or self.student,
            slot=slot,
            programme="caps",
            subject="mathematics",
            level="Grade 12",
            topic="Calculus",
            status="confirmed",
            recording_agreed_at=now if agreed else None,
            **changes,
        )

    def finished(self, hours_ago=2, **changes):
        changes = {"recording_set_at": timezone.now(), "zoom_host_id": "host-1", **changes}
        return self.book(-timedelta(hours=hours_ago), **changes)

    def video(self, booking, name="file-1", *, start=0, end=60, kind="shared_screen_with_speaker_view", **changes):
        begin = booking.slot.starts_at
        return {
            "id": name,
            "file_type": "MP4",
            "status": "completed",
            "recording_type": kind,
            "download_url": f"https://us02web.zoom.us/rec/{name}",
            "recording_start": (begin + timedelta(minutes=start)).isoformat(),
            "recording_end": (begin + timedelta(minutes=end)).isoformat(),
            **changes,
        }

    def meeting(self, *files, name="meeting-1"):
        self.zoom.meetings.append({"uuid": name, "id": 12345678901, "recording_files": list(files)})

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
        self.book(timedelta(minutes=5))
        self.assertEqual((switch_on_live_class_recording(), save_live_class_recordings()), (0, 0))
        self.assertEqual(self.zoom.set, [])

    # Switching on

    def test_recording_is_switched_on_shortly_before_class(self):
        soon, later = self.book(timedelta(minutes=15)), self.book(timedelta(hours=2))
        self.assertEqual(switch_on_live_class_recording(), 1)
        self.assertEqual(switch_on_live_class_recording(), 0)
        self.assertEqual(self.zoom.set, [("12345678901", True)])
        soon.refresh_from_db()
        later.refresh_from_db()
        self.assertEqual(soon.zoom_host_id, "host-1")
        self.assertIsNone(later.recording_set_at)

    def test_recording_is_switched_off_for_a_student_who_did_not_agree(self):
        self.book(timedelta(minutes=5), agreed=False)
        switch_on_live_class_recording()
        self.assertEqual(self.zoom.set, [("12345678901", False)])

    def test_a_link_from_another_account_is_reported_and_tried_again(self):
        booking = self.book(timedelta(minutes=5))
        self.zoom.foreign = True
        switch_on_live_class_recording()
        booking.refresh_from_db()
        self.assertIn("not in the academy's Zoom account", booking.recording_problem)
        self.zoom.foreign = False
        self.assertEqual(switch_on_live_class_recording(), 1)
        booking.refresh_from_db()
        self.assertEqual(booking.recording_problem, "")

    def test_a_link_without_a_meeting_number_is_reported(self):
        booking = self.book(timedelta(minutes=5), link="https://zoom.us/my/thabo")
        switch_on_live_class_recording()
        booking.refresh_from_db()
        self.assertIn("not a Zoom meeting link", booking.recording_problem)

    # Saving

    def test_the_best_video_is_saved_and_then_cleared_from_zoom(self):
        booking = self.finished()
        self.meeting(
            self.video(booking, "gallery", kind="gallery_view"),
            self.video(booking, "board"),
            {"id": "chat", "file_type": "CHAT", "download_url": "https://zoom.us/rec/chat"},
        )
        self.assertEqual(save_live_class_recordings(), 1)
        self.assertEqual(self.zoom.trashed, [])
        recording = LiveClassRecording.objects.get()
        self.assertEqual((recording.zoom_file_id, recording.booking), ("board", booking))
        self.assertRegex(recording.s3_key, rf"^live-class-recordings/\d{{4}}/\d{{2}}/{booking.reference}/.+\.mp4$")
        self.assertEqual(self.bucket.files, {recording.s3_key: VIDEO})
        self.assertEqual(self.bucket.extra["ServerSideEncryption"], "AES256")
        self.assertEqual(save_live_class_recordings(), 0)
        self.assertEqual(self.zoom.trashed, ["meeting-1"])

    def test_each_part_of_a_restarted_recording_is_saved(self):
        booking = self.finished()
        self.meeting(self.video(booking, "one", end=20), self.video(booking, "two", start=25))
        self.assertEqual([save_live_class_recordings() for _ in range(3)], [1, 1, 0])
        self.assertEqual(booking.recordings.count(), 2)

    def test_an_incomplete_video_is_not_kept_and_does_not_block_the_next(self):
        booking = self.finished()
        self.meeting(self.video(booking, "one", end=20), self.video(booking, "two", start=25))
        self.zoom.broken = {"https://us02web.zoom.us/rec/one"}
        self.assertEqual(save_live_class_recordings(), 1)
        failed = LiveClassRecording.objects.get(zoom_file_id="one")
        self.assertEqual((failed.saved_at, failed.last_error), (None, "The video arrived incomplete."))
        self.assertEqual(len(self.bucket.files), 1)
        save_live_class_recordings()
        self.assertEqual(self.zoom.trashed, [])
        self.zoom.broken = set()
        self.assertEqual(save_live_class_recordings(), 1)

    def test_a_reused_link_gives_each_student_their_own_video(self):
        first = self.finished(5)
        second = self.finished(2, student=make_student("sipho"))
        self.meeting(self.video(second, "second"), name="b")
        self.meeting(self.video(first, "first"), name="a")
        save_live_class_recordings()
        save_live_class_recordings()
        self.assertEqual(first.recordings.get().zoom_file_id, "first")
        self.assertEqual(second.recordings.get().zoom_file_id, "second")

    def test_a_video_that_runs_into_another_class_is_for_admins_only(self):
        first = self.finished(3)
        self.finished(2, student=make_student("sipho"))
        self.meeting(self.video(first, end=80))
        save_live_class_recordings()
        self.assertTrue(first.recordings.get().admin_only)
        self.assertFalse(service.watchable_recordings().exists())

    def test_a_video_showing_a_student_who_did_not_agree_is_not_saved(self):
        first = self.finished(3)
        self.finished(2, student=make_student("sipho"), agreed=False)
        self.meeting(self.video(first, end=80))
        self.assertEqual(save_live_class_recordings(), 0)
        self.assertFalse(LiveClassRecording.objects.exists())
        self.assertEqual(self.zoom.trashed, [])

    def test_a_video_from_outside_class_time_is_not_saved(self):
        booking = self.finished(10)
        self.meeting(self.video(booking, start=200, end=260))
        self.assertEqual(save_live_class_recordings(), 0)

    # Watching

    def saved(self, **changes):
        booking = self.finished()
        values = {"saved_at": timezone.now(), "s3_key": "live-class-recordings/x.mp4", **changes}
        return LiveClassRecording.objects.create(
            booking=booking,
            zoom_file_id=uuid.uuid4().hex,
            started_at=booking.slot.starts_at,
            ended_at=booking.slot.ends_at,
            **values,
        )

    def get(self, name, recording, user):
        client = APIClient()
        client.force_authenticate(user)
        with patch("content.class_recording_views.watch_url", return_value="https://s3.example.test/x"):
            return client.get(reverse(name, args=[recording.booking.reference, recording.pk]))

    def test_only_the_student_and_their_tutor_get_a_link(self):
        recording = self.saved()
        student, stranger = principal(self.student), principal(make_student("sipho"))
        self.assertEqual(self.get("student-class-recording", recording, student).json()["url"][:5], "https")
        self.assertEqual(self.get("student-class-recording", recording, stranger).status_code, 404)
        self.assertEqual(self.get("tutor-class-recording", recording, self.tutor).status_code, 200)
        self.assertEqual(self.get("tutor-class-recording", recording, make_tutor("lerato")).status_code, 404)

    def test_expired_unsaved_and_shared_videos_cannot_be_watched(self):
        for changes in (
            {"saved_at": timezone.now() - timedelta(days=366)},
            {"saved_at": None},
            {"admin_only": True},
        ):
            recording = self.saved(**changes)
            response = self.get("student-class-recording", recording, principal(self.student))
            self.assertEqual(response.status_code, 404, changes)

    def test_student_booking_and_tutor_dashboard_list_the_video(self):
        recording = self.saved()
        client = APIClient()
        client.force_authenticate(principal(self.student))
        body = client.get(f"/api/v1/student/live-classes/bookings/{recording.booking.reference}/").json()
        self.assertEqual([(row["id"], row["minutes"]) for row in body["recordings"]], [(recording.pk, 60)])
        self.assertTrue(body["will_be_recorded"])
        LiveClassBooking.objects.update(gateway_verified_at=timezone.now())
        client.force_authenticate(self.tutor)
        body = client.get(reverse("tutor-dashboard")).json()
        self.assertEqual(body["bookings"][0]["recordings"][0]["id"], recording.pk)
        self.assertTrue(body["recording_enabled"])

    def test_only_super_admins_open_the_recordings_folder(self):
        recording = self.saved(admin_only=True)
        listing = reverse("admin:content_liveclassrecording_changelist")
        watch = reverse("admin:content_liveclassrecording_watch", args=[recording.pk])
        users = get_user_model().objects
        self.client.force_login(users.create_user("staff", is_staff=True))
        self.assertEqual({self.client.get(url).status_code for url in (listing, watch)}, {403})
        self.client.force_login(users.create_superuser("owner", "owner@example.test"))
        self.assertContains(self.client.get(listing), watch)
        with patch("content.admin.watch_url", return_value="https://s3.example.test/x"):
            self.assertRedirects(self.client.get(watch), "https://s3.example.test/x", fetch_redirect_response=False)
        problems = self.client.get(reverse("admin:content_liveclassbooking_changelist"), {"recording": "saved"})
        self.assertContains(problems, recording.booking.reference)


class ZoomClientTests(SimpleTestCase):
    def client_with(self, *answers):
        self.requests = []
        waiting = [{"access_token": "secret"}, *answers]

        class Opener:
            def open(_, request, timeout):
                self.requests.append(request)
                answer = waiting.pop(0)
                if isinstance(answer, Exception):
                    raise answer
                return FakeResponse(json.dumps(answer).encode() if answer is not None else b"")

        patcher = patch.object(zoom_module, "build_opener", lambda *_: Opener())
        patcher.start()
        self.addCleanup(patcher.stop)
        return ZoomClient()

    def test_recording_is_set_on_the_meeting(self):
        client = self.client_with({"host_id": "host-1"}, None)
        self.assertEqual(client.set_recording("123456789", True), "host-1")
        change = self.requests[-1]
        self.assertEqual((change.method, change.full_url), ("PATCH", "https://api.zoom.us/v2/meetings/123456789"))
        self.assertEqual(json.loads(change.data), {"settings": {"auto_recording": "cloud"}})

    def test_a_meeting_outside_the_account_has_a_clear_message(self):
        missing = HTTPError("https://api.zoom.us", 404, "", {}, None)
        with self.assertRaisesMessage(ZoomError, "not in the academy's Zoom account"):
            self.client_with(missing).set_recording("123456789", True)

    def test_meeting_ids_with_slashes_are_encoded_twice(self):
        self.client_with(None).trash_recording("/a//b==")
        self.assertIn("/meetings/%252Fa%252F%252Fb%253D%253D/recordings", self.requests[-1].full_url)

    def test_the_token_goes_only_to_zoom_and_is_not_repeated_on_redirects(self):
        client = self.client_with({})
        with self.assertRaises(ZoomError):
            client.open_download("https://zoom.us.example.test/rec/1")
        client.open_download("https://us02web.zoom.us/rec/1")
        self.assertNotIn("Authorization", self.requests[-1].headers)
        self.assertIn("Authorization", self.requests[-1].unredirected_hdrs)

    def test_meeting_number_comes_only_from_zoom_links(self):
        self.assertEqual(meeting_id(LINK), "12345678901")
        for link in ("https://zoom.us/my/name", "https://example.test/j/123456789", "http://zoom.us/j/123456789"):
            self.assertIsNone(meeting_id(link))
