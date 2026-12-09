"""Verify course and requested-video mail using isolated Postgres, Valkey and SMTP."""
from email import policy
from email.parser import BytesParser
import json
import os
import sys
import time
from urllib.request import urlopen

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "amaris_cms.settings")
import django
django.setup()

from amaris_cms.celery import app
from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.files.storage import storages
from django.db import connection
from django.urls import reverse
from django.utils import timezone
from content.models import Enrollment, Payment, SiteSettings, VideoRequest
from content.payment_models import NotificationOutbox
from content.services.invoices import archive_invoice_pdf
from content.services.official_letterhead import ACADEMY_LOGO_URL
from content.services.payments import process_payfast_notification
from content.services.video_requests import process_video_request_notification
from content.test_payments import MockPayFastGateway as CourseGateway, PayFastPaymentAuthorityTests
from content.test_video_requests import MockPayFastGateway as VideoGateway, VideoRequestWorkflowTests

COURSE_EMAIL = "payment.student@example.test"
VIDEO_EMAIL = "video.student@example.test"
BASE = "http://video-qa-mail:8025/api/v1/"
BATCH = {
    "deliver-transactional-email",
    "deliver-video-request-notifications",
}

def api(path, json_output=True):
    with urlopen(BASE + path, timeout=4) as response:
        return json.load(response) if json_output else response.read()

def rows():
    return api("messages")["messages"] or []

def wait_total(total):
    for _ in range(32):
        if len(rows()) >= total:
            break
        time.sleep(2)
    assert len(rows()) == total, [r.get("Subject") for r in rows()]

def validate(prefix, recipient, invoice=False, excludes=()):
    matched = [r for r in rows() if r["Subject"].startswith(prefix)]
    assert len(matched) == 1, (prefix, [r.get("Subject") for r in rows()])
    msg = api("message/" + matched[0]["ID"])
    assert [r["Address"] for r in msg["To"]] == [recipient]
    assert not msg.get("Cc") and not msg.get("Bcc")
    assert msg["From"]["Address"] == "admin@example.test"
    html, plain = msg["HTML"], msg["Text"]
    assert ACADEMY_LOGO_URL in html and "<table" in html
    for expected in ("Amaris Mathematics Academy", "Amaris QA address"):
        assert expected in html and expected in plain, expected
    assert all(v not in html and v not in plain for v in excludes)
    raw = api(f"message/{matched[0]['ID']}/raw", False)
    mime = BytesParser(policy=policy.default).parsebytes(raw)
    attachments = list(mime.iter_attachments())
    assert len(attachments) == int(invoice), (prefix, len(attachments))
    if invoice:
        att = attachments[0]
        assert att.get_filename().endswith(".pdf") and att.get_content_type() == "application/pdf"
        assert att.get_payload(decode=True).startswith(b"%PDF-")

def stage_pending():
    assert not Payment.objects.exists() and not VideoRequest.objects.exists() and not rows()
    SiteSettings.objects.create(site_name="Amaris Mathematics Academy", managing_director="QA Director",
                                phone="010 555 0100", address="Amaris QA address", email="admin@example.test")
    course = PayFastPaymentAuthorityTests()
    course.setUp()
    video = VideoRequestWorkflowTests()
    video.setUp()
    video.create_checkout()
    video.create_checkout(student=video.other_student, key="unpaid-video-fixture")
    assert not NotificationOutbox.objects.exists()
    print("Created one pending course checkout and two unpaid video requests; no external credentials.")

def settle():
    assert not rows(), "Pending checkouts sent mail before payment"
    print("PASS: scheduled worker sent nothing for unpaid checkouts.")
    payment = Payment.objects.get()
    course = PayFastPaymentAuthorityTests()
    from types import SimpleNamespace
    course.student, course.course = payment.student, payment.course
    course.checkout = SimpleNamespace(payment_reference=payment.reference)
    cdata = course.callback()
    process_payfast_notification(cdata, gateway=CourseGateway())
    process_payfast_notification(cdata, gateway=CourseGateway())
    assert NotificationOutbox.objects.count() == Enrollment.objects.count() == 1
    video = VideoRequest.objects.get(student__email=VIDEO_EMAIL)
    vd = VideoRequestWorkflowTests().callback(video)
    process_video_request_notification(vd, gateway=VideoGateway())
    process_video_request_notification(vd, gateway=VideoGateway())
    video.refresh_from_db()
    assert video.status == VideoRequest.Status.QUEUED and video.gateway_verified_at
    assert archive_invoice_pdf(video).startswith(b"%PDF-")

def queue_then_record():
    wait_total(3)
    validate("Amaris payment confirmed", COURSE_EMAIL, invoice=True)
    validate("Amaris video request paid and queued", VIDEO_EMAIL, invoice=True)
    validate("Your Amaris video request is next", VIDEO_EMAIL)
    assert NotificationOutbox.objects.get().status == NotificationOutbox.Status.SENT
    video = VideoRequest.objects.get(student__email=VIDEO_EMAIL)
    assert video.confirmation_sent_at and video.position_one_sent_at
    print("PASS: exact student audiences, branded HTML/plain text, both valid PDF invoices, first-in-queue notice, and callback replay produced no duplicate.")
    video.assigned_tutor = get_user_model().objects.create_user("qa-video-tutor", email="tutor@example.test")
    video.status = VideoRequest.Status.RECORDING
    video.full_clean()
    video.save()

def recording_then_ready():
    wait_total(4)
    validate("Recording started", VIDEO_EMAIL)
    video = VideoRequest.objects.get(student__email=VIDEO_EMAIL)
    assert video.recording_sent_at
    video.status = VideoRequest.Status.READY
    video.video_provider = VideoRequest.VideoProvider.DIRECT
    video.video_external_id = "qa-private/no-email-object-key.mp4"
    video.video_ready_at = timezone.now()
    from django.core.files.base import ContentFile
    assert storages["student_private"].save(video.video_external_id, ContentFile(b"synthetic")) == video.video_external_id
    video.full_clean()
    video.save()
    print("PASS: assigned tutor recording transition notified only the requester.")

def verify_ready():
    wait_total(5)
    validate("Your Amaris video is ready", VIDEO_EMAIL, excludes=("qa-private", "no-email-object-key.mp4"))
    video = VideoRequest.objects.get(student__email=VIDEO_EMAIL)
    assert video.ready_notification_sent_at
    innocent = VideoRequest.objects.get(gateway_verified_at__isnull=True, ready_notification_sent_at__isnull=True)
    qa = VideoRequestWorkflowTests()
    owner = qa.authenticated_client(video.student)
    other = qa.authenticated_client(innocent.student)
    course_student = qa.authenticated_client(Payment.objects.get().student)
    notifications_url = reverse("student-notifications")
    response = owner.get(notifications_url, secure=True)
    assert response.status_code == 200 and len(response.data) == 4
    assert all(row["delivery_status"] == "Sent" and row["href"].endswith(video.reference) for row in response.data)
    assert other.get(notifications_url, secure=True).data == []
    course_feed = course_student.get(notifications_url, secure=True).data
    assert len(course_feed) == 1 and course_feed[0]["category"] == "payment" and course_feed[0]["delivery_status"] == "Sent"
    status_url = reverse("video-request-status", args=[video.reference])
    detail = owner.get(status_url, secure=True)
    assert detail.data["invoice_ready"] is True and detail.data["video"]["direct_download_url"]
    assert other.get(status_url, secure=True).status_code == 404
    print("PASS: private dashboard events match SMTP delivery and link to only the owner's ready video record.")
    time.sleep(34)
    assert len(rows()) == 5, "Scheduled scan sent duplicate messages"
    print("PASS: next Beat scan sent no duplicate messages.")

def confirm_bad_row_guard():
    item = VideoRequest.objects.get(gateway_verified_at__isnull=True)
    item.status = VideoRequest.Status.READY
    item.video_ready_at = timezone.now()
    item.save(update_fields=["status", "video_ready_at"])
    time.sleep(34)
    assert len(rows()) == 5, "One inconsistent unpaid READY row received a false ready email."
    print("PASS: notification worker skipped inconsistent unpaid READY record.")

def verify_fast_fulfilment():
    fixture = VideoRequestWorkflowTests()
    fixture.student = VideoRequest.objects.get(student__email=VIDEO_EMAIL).student
    checkout = fixture.create_checkout(key="qa-video-fast-fulfilment")
    item = VideoRequest.objects.get(reference=checkout.request_reference)
    process_video_request_notification(fixture.callback(item), gateway=VideoGateway())
    item.refresh_from_db()
    item.status = VideoRequest.Status.REVIEW
    item.save(update_fields=["status"])
    wait_total(6)
    validate(f"Amaris video request payment confirmed — {item.ticket_number}", VIDEO_EMAIL, invoice=True,
             excludes=("in the paid queue", "Queue position:"))
    item.refresh_from_db()
    assert item.confirmation_sent_at and item.invoice_number
    status_url = reverse("video-request-status", args=[item.reference])
    assert fixture.authenticated_client().get(status_url, secure=True).data["invoice_ready"] is True
    time.sleep(33)
    assert len(rows()) == 6, "A repeated scan sent another fast-fulfilment invoice."
    print("PASS: payment/invoice email still sent once when fulfilment advanced before the first mail scan.")


from pathlib import Path
from io import BytesIO
from botocore.exceptions import ClientError
from content.services import requested_video_media
from content.services.course_media import REQUEST_VIDEO_PREFIX, valid_requested_video_key

S3_FIXTURES = Path("/app/media/s3-wire-fixtures")
MP4_HEADER_FIXTURE = b"\x00\x00\x00\x18ftypisom\x00\x00\x02\x00synthetic-wire-test"
FAILURE = Path("/app/media/s3-head-unavailable")
TARGET_SUFFIX = "/deadbeefdeadbeefdeadbeefdeadbeef.mp4"
HEALTHY_SUFFIX = "/aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa.mp4"

class IsolatedS3Transport:
    """Provider API fixture only; the application verifier still performs all checks."""
    def _path(self, bucket, key):
        assert bucket == "private-video-isolated-qa"
        assert key.startswith(REQUEST_VIDEO_PREFIX)
        assert ".." not in key.split("/")
        return S3_FIXTURES / key

    def head_object(self, *, Bucket, Key):
        path = self._path(Bucket, Key)
        if Key.endswith(TARGET_SUFFIX) and FAILURE.exists():
            raise TimeoutError("Synthetic temporary HeadObject failure.")
        if not path.is_file():
            raise ClientError({"Error": {"Code": "NoSuchKey"}}, "HeadObject")
        return {"ContentLength": path.stat().st_size, "ServerSideEncryption": "AES256", "ContentType": "video/mp4"}

    def get_object(self, *, Bucket, Key, Range=None):
        path = self._path(Bucket, Key)
        head = self.head_object(Bucket=Bucket, Key=Key)
        data = path.read_bytes()
        if Range:
            assert Range == "bytes=0-15"
            head["ContentRange"] = f"bytes 0-15/{len(data)}"
            data = data[:16]
            head["ContentLength"] = len(data)
        return {**head, "Body": BytesIO(data)}


requested_video_media.s3_client = IsolatedS3Transport


def run_worker():
    app.worker_main(["worker", "-Q", "notifications", "--pool=solo", "--loglevel=INFO"])


def _make_ready(item, suffix):
    item.status = VideoRequest.Status.READY
    item.video_ready_at = timezone.now()
    item.video_provider = VideoRequest.VideoProvider.S3
    item.video_external_id = REQUEST_VIDEO_PREFIX + item.pk.hex + suffix
    assert valid_requested_video_key(item.pk, item.video_external_id)
    item.full_clean()
    item.save()


def _store_test_object(item, content):
    path = S3_FIXTURES / item.video_external_id
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)


def seed_missing_and_healthy():
    target = VideoRequest.objects.get(student__email=VIDEO_EMAIL)
    other = VideoRequest.objects.get(gateway_verified_at__isnull=True)
    dto = VideoRequestWorkflowTests().callback(other)
    process_video_request_notification(dto, gateway=VideoGateway())
    other.refresh_from_db()
    _make_ready(target, TARGET_SUFFIX)
    _make_ready(other, HEALTHY_SUFFIX)
    _store_test_object(other, MP4_HEADER_FIXTURE)
    qa = VideoRequestWorkflowTests()
    download = reverse("video-request-video", args=[target.reference])
    assert qa.authenticated_client(target.student).get(download, secure=True).status_code == 404
    print("PASS: privately scoped paid S3 row whose object is absent returns 404 to its owner.")


def verify_missing_and_inject_timeout():
    wait_total(4)
    target = VideoRequest.objects.get(student__email=VIDEO_EMAIL)
    other = VideoRequest.objects.exclude(pk=target.pk).get()
    validate(f"Your Amaris video is ready — {other.ticket_number}", other.student.email, excludes=(other.video_external_id,))
    assert other.ready_notification_sent_at and target.ready_notification_sent_at is None
    print("PASS: missing private S3 object suppressed ready email without blocking another student.")
    FAILURE.touch()
    _store_test_object(target, MP4_HEADER_FIXTURE)


def verify_timeout_and_restore():
    time.sleep(35)
    target = VideoRequest.objects.get(student__email=VIDEO_EMAIL)
    assert FAILURE.exists()
    assert len(rows()) == 4 and target.ready_notification_sent_at is None
    print("PASS: temporary S3 HeadObject failure kept ready notification pending.")
    FAILURE.unlink()


def verify_storage_recovery():
    wait_total(5)
    target = VideoRequest.objects.get(student__email=VIDEO_EMAIL)
    validate(f"Your Amaris video is ready — {target.ticket_number}", VIDEO_EMAIL, excludes=(target.video_external_id,))
    assert target.ready_notification_sent_at
    qa = VideoRequestWorkflowTests()
    download = reverse("video-request-video", args=[target.reference])
    owner = qa.authenticated_client(target.student)
    response = owner.get(download, secure=True, HTTP_RANGE="bytes=0-15")
    assert response.status_code == 206
    assert b"".join(response.streaming_content) == MP4_HEADER_FIXTURE[:16]
    other = VideoRequest.objects.exclude(pk=target.pk).get()
    assert qa.authenticated_client(other.student).get(download, secure=True).status_code == 404
    time.sleep(34)
    assert len(rows()) == 5
    print("PASS: recovered S3 media returned owner-only HTTP 206 and exactly one branded ready email.")

def beat():
    selected = {k: v for k, v in settings.CELERY_BEAT_SCHEDULE.items() if k in BATCH}
    assert set(selected) == BATCH
    assert all(v["options"]["queue"] == "notifications" and v["schedule"] == 30.0 for v in selected.values())
    app.conf.beat_schedule = selected
    app.Beat(schedule="/tmp/synthetic-video-notification-beat", loglevel="INFO").run()

assert connection.settings_dict["HOST"] == "video-qa-db"
assert connection.settings_dict["NAME"] == "qa"
assert settings.EMAIL_HOST == "video-qa-mail"
assert settings.DEFAULT_FROM_EMAIL.endswith("<admin@example.test>")
{f.__name__: f for f in (stage_pending, settle, queue_then_record, recording_then_ready, verify_ready, confirm_bad_row_guard, verify_fast_fulfilment, run_worker, seed_missing_and_healthy, verify_missing_and_inject_timeout, verify_timeout_and_restore, verify_storage_recovery, beat)}[sys.argv[1]]()
