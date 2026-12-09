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


def _make_ready(item, key):
    item.status = VideoRequest.Status.READY
    item.video_ready_at = timezone.now()
    item.video_provider = VideoRequest.VideoProvider.DIRECT
    item.video_external_id = key
    item.full_clean()
    item.save()


def seed_missing_and_healthy():
    from django.core.files.base import ContentFile
    from qa_video_storage_settings import RECOVERABLE

    target = VideoRequest.objects.get(student__email=VIDEO_EMAIL)
    other = VideoRequest.objects.get(gateway_verified_at__isnull=True)
    dto = VideoRequestWorkflowTests().callback(other)
    process_video_request_notification(dto, gateway=VideoGateway())
    other.refresh_from_db()
    _make_ready(target, RECOVERABLE)
    _make_ready(other, "qa-ready/healthy.mp4")
    assert not storages["student_private"].exists(target.video_external_id)
    storages["student_private"].save(other.video_external_id, ContentFile(b"Healthy isolated asset"))
    qa = VideoRequestWorkflowTests()
    download = reverse("video-request-video", args=[target.reference])
    assert qa.authenticated_client(target.student).get(download, secure=True).status_code == 404
    print("PASS: accepted paid READY metadata for missing direct object, but actual Django playback endpoint returned 404.")


def verify_missing_and_inject_timeout():
    from django.core.files.base import ContentFile
    from qa_video_storage_settings import FAILURE, RECOVERABLE

    wait_total(4)
    target = VideoRequest.objects.get(student__email=VIDEO_EMAIL)
    other = VideoRequest.objects.exclude(pk=target.pk).get()
    title = f"Your Amaris video is ready — {other.ticket_number}"
    validate(title, other.student.email, excludes=(other.video_external_id,))
    assert other.ready_notification_sent_at and target.ready_notification_sent_at is None
    print("PASS: no false alert for the missing object; another student's valid ready alert was not blocked.")
    FAILURE.touch()
    assert storages["student_private"].save(RECOVERABLE, ContentFile(b"Restored isolated asset")) == RECOVERABLE


def verify_timeout_and_restore():
    from qa_video_storage_settings import FAILURE

    time.sleep(35)
    target = VideoRequest.objects.get(student__email=VIDEO_EMAIL)
    assert FAILURE.exists()
    try:
        storages["student_private"].size(target.video_external_id)
    except TimeoutError:
        pass
    else:
        raise AssertionError("Expected the isolated provider's configured timeout.")
    assert len(rows()) == 4 and target.ready_notification_sent_at is None
    print("PASS: transient metadata failure left ready email pending instead of reporting readiness.")
    FAILURE.unlink()


def verify_storage_recovery():
    wait_total(5)
    target = VideoRequest.objects.get(student__email=VIDEO_EMAIL)
    validate(f"Your Amaris video is ready — {target.ticket_number}", VIDEO_EMAIL, excludes=(target.video_external_id,))
    assert target.ready_notification_sent_at
    qa = VideoRequestWorkflowTests()
    download = reverse("video-request-video", args=[target.reference])
    response = qa.authenticated_client(target.student).get(download, secure=True)
    assert response.status_code == 200 and b"".join(response.streaming_content) == b"Restored isolated asset"
    time.sleep(34)
    assert len(rows()) == 5
    print("PASS: restored object streamed to the owner and triggered exactly one branded ready email.")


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
{f.__name__: f for f in (stage_pending, settle, queue_then_record, recording_then_ready, verify_ready, confirm_bad_row_guard, verify_fast_fulfilment, seed_missing_and_healthy, verify_missing_and_inject_timeout, verify_timeout_and_restore, verify_storage_recovery, beat)}[sys.argv[1]]()
