"""Isolated API/DB/Beat/SMTP acceptance of optional media upload notices."""
import json
import os
import sys
import time
import uuid
from io import BytesIO
from urllib.request import urlopen

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "amaris_cms.settings")
import django
django.setup()

from amaris_cms.celery import app
from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group, Permission
from django.core import signing
from django.db import connection
from django.test import override_settings
from django.urls import reverse
from django.utils import timezone
from rest_framework.test import APIClient

from content.media_notification_models import MediaUploadNotice as Notice
from content.models import SiteSettings, StudentRecord, VideoAsset, VideoRequest
from content.services import course_media, requested_video_media
from content.services.official_letterhead import ACADEMY_LOGO_URL

SMTP = "http://video-qa-mail:8025/api/v1/"
TUTOR = "upload-tutor@example.test"
REVIEW = "media-reviewer@example.test"
OUTSIDER = "not-authorized@example.test"
STUDENT = "video-requester@example.test"
MEDIA = b"\x00\x00\x00\x18ftypisom\x00\x00\x02\x00synthetic-upload-receipt"
PRIVATE_TITLE = "QA not-for-email upload title"
TUTOR_SUBJECT = "Amaris tutor video upload received"
REVIEW_SUBJECT = "Amaris video upload ready for staff review"

class S3Fixture:
    keys = set()

    def head_object(self, *, Bucket, Key):
        assert Bucket == "private-video-isolated-qa" and Key in self.keys
        return {"ContentLength": len(MEDIA), "ContentType": "video/mp4", "ServerSideEncryption": "AES256"}

    def get_object(self, *, Bucket, Key, Range):
        self.head_object(Bucket=Bucket, Key=Key)
        assert Range == "bytes=0-15"
        return {"Body": BytesIO(MEDIA[:16])}

def api(path):
    with urlopen(SMTP + path, timeout=5) as response:
        return json.load(response)

def emails():
    return api("messages")["messages"] or []

def await_emails(total):
    for _ in range(34):
        if len(emails()) >= total:
            break
        time.sleep(2)
    assert len(emails()) == total, [m["Subject"] for m in emails()]

def prepare_people():
    user = get_user_model()
    tutor, _ = user.objects.get_or_create(username="qa-upload-tutor", defaults={"email": TUTOR})
    tutor.groups.add(Group.objects.get_or_create(name="Tutors")[0])
    reviewer, _ = user.objects.get_or_create(
        username="qa-upload-reviewer", defaults={"email": REVIEW, "is_staff": True}
    )
    reviewer.user_permissions.add(*Permission.objects.filter(
        content_type__app_label="content", codename__in=("change_videoasset", "change_videorequest")
    ))
    user.objects.get_or_create(username="qa-unauthorized-staff", defaults={"email": OUTSIDER, "is_staff": True})
    return tutor, reviewer

def sign(tutor, record_id, key, scope):
    S3Fixture.keys.add(key)
    return signing.dumps({
        "admin": str(tutor.pk), "asset": str(record_id), "provider": "s3", "scope": scope,
        "ref": key, "size": len(MEDIA), "title": PRIVATE_TITLE,
    }, salt="academy-video-upload")

def client_for(tutor):
    client = APIClient()
    client.force_authenticate(tutor)
    return client

def submit_course(tutor):
    record_id = uuid.uuid4()
    key = f"academy-media/videos/{uuid.uuid4().hex}.mp4"
    dto = {"provider": "s3", "submission": record_id, "ticket": sign(tutor, record_id, key, "tutor")}
    path = reverse("tutor-video-finish")
    client = client_for(tutor)
    response = client.post(path, dto, format="json", secure=True)
    assert response.status_code == 201, response.data
    replay = client.post(path, dto, format="json", secure=True)
    assert replay.status_code == 200, replay.data
    assert not VideoAsset.objects.get(pk=record_id).is_published
    return record_id

def submit_request(tutor):
    student, _ = StudentRecord.objects.get_or_create(
        email=STUDENT, defaults={"supabase_user_id": uuid.uuid4(), "first_name": "Private"}
    )
    paid = timezone.now()
    unique = uuid.uuid4().hex
    item = VideoRequest.objects.create(
        student=student, assigned_tutor=tutor, reference=f"QA-{unique}", idempotency_key=unique,
        programme="caps", subject="mathematics", level="Grade 12", topic=PRIVATE_TITLE,
        amount=450, request_type=VideoRequest.RequestType.CHAPTER_TOPIC, paid_at=paid,
        gateway_verified_at=paid, ticket_number=f"QA-TICKET-{unique}", status=VideoRequest.Status.TUTOR_ASSIGNED,
    )
    key = course_media.REQUEST_VIDEO_PREFIX + item.pk.hex + "/" + uuid.uuid4().hex + ".mp4"
    dto = {"request_id": item.pk, "ticket": sign(tutor, item.pk, key, course_media.REQUEST_SCOPE)}
    path = reverse("tutor-requested-video-finish")
    client = client_for(tutor)
    response = client.post(path, dto, format="json", secure=True)
    assert response.status_code == 200, response.data
    replay = client.post(path, dto, format="json", secure=True)
    assert replay.status_code == 200, replay.data
    item.refresh_from_db()
    assert item.status == VideoRequest.Status.REVIEW and item.video_ready_at is None
    return item.pk

def seed_off():
    assert not settings.MEDIA_UPLOAD_NOTICES_ENABLED
    tutor, _ = prepare_people()
    submit_course(tutor)
    submit_request(tutor)
    assert not Notice.objects.exists() and not emails()
    with connection.cursor() as cursor:
        cursor.execute("SELECT relrowsecurity FROM pg_class WHERE oid = %s::regclass", [Notice._meta.db_table])
        assert cursor.fetchone() == (True,)
        for role in ("anon", "authenticated"):
            cursor.execute("SELECT has_table_privilege(%s, %s, 'SELECT')", [role, Notice._meta.db_table])
            assert cursor.fetchone() == (False,)
    print("PASS: option defaults off, both successful uploads remained private and sent nothing; outbox has PostgreSQL RLS.")

def seed_on():
    assert settings.MEDIA_UPLOAD_NOTICES_ENABLED and settings.MEDIA_REVIEW_NOTIFICATION_EMAIL == REVIEW
    SiteSettings.objects.create(site_name="Amaris Mathematics Academy", managing_director="QA Director",
                                phone="010 555 0100", address="Amaris QA address", email="admin@example.test")
    tutor, _ = prepare_people()
    client = client_for(tutor)
    response = client.post(reverse("tutor-video-finish"),
                           {"provider": "s3", "submission": uuid.uuid4(), "ticket": "invalid"},
                           format="json", secure=True)
    assert response.status_code == 400 and not Notice.objects.exists()
    with override_settings(MEDIA_REVIEW_NOTIFICATION_EMAIL=OUTSIDER):
        from django.db import transaction
        with transaction.atomic():
            bad_dest = submit_course(tutor)
            assert list(Notice.objects.filter(record_id=bad_dest).values_list("recipient", flat=True)) == [TUTOR]
            transaction.set_rollback(True)
    course_id = submit_course(tutor)
    video_id = submit_request(tutor)
    assert Notice.objects.count() == 4
    for pk in (course_id, video_id):
        assert set(Notice.objects.filter(record_id=pk).values_list("recipient", flat=True)) == {TUTOR, REVIEW}
    assert not emails()
    print("PASS: successful finalizations queued one notice per authorized recipient; invalid tickets, unauthorized staff, and replays wrote no extra notices.")

def beat():
    schedule = settings.CELERY_BEAT_SCHEDULE["deliver-media-upload-notices"]
    assert schedule["options"]["queue"] == "notifications" and schedule["schedule"] == 30.0
    app.Beat(schedule="/tmp/media-upload-qa-beat", loglevel="INFO").run()

def validate():
    await_emails(4)
    notices = list(Notice.objects.all())
    assert len(notices) == 4 and all(n.state == Notice.State.SENT and n.sent_at for n in notices)
    details = [api("message/" + row["ID"]) for row in emails()]
    for notice in notices:
        subject = TUTOR_SUBJECT if notice.audience == Notice.Audience.TUTOR else REVIEW_SUBJECT
        matches = [m for m in details if m["Subject"] == subject and str(notice.record_id) in m["Text"]]
        assert len(matches) == 1
        msg = matches[0]
        assert [r["Address"] for r in msg["To"]] == [notice.recipient]
        assert not msg.get("Cc") and not msg.get("Bcc") and not msg.get("Attachments")
        assert ACADEMY_LOGO_URL in msg["HTML"] and "Amaris Mathematics Academy" in msg["Text"]
        for hidden in ("academy-media/", PRIVATE_TITLE, STUDENT, OUTSIDER):
            assert hidden not in msg["Text"] and hidden not in msg["HTML"]
    print("PASS: real scheduled SMTP delivered separate, officially letterheaded subject-appropriate messages with no private object link or student disclosure.")

def revoke_reviewer():
    tutor, reviewer = prepare_people()
    record_id = submit_course(tutor)
    assert Notice.objects.filter(record_id=record_id, state=Notice.State.PENDING).count() == 2
    reviewer.user_permissions.clear()

def verify_revocation():
    await_emails(5)
    cancelled = Notice.objects.get(state=Notice.State.CANCELLED)
    assert cancelled.recipient == REVIEW and Notice.objects.filter(record_id=cancelled.record_id,
                                                                  state=Notice.State.SENT, recipient=TUTOR).exists()
    time.sleep(34)
    assert len(emails()) == 5
    print("PASS: revoked reviewer was not contacted; tutor receipt sent once; repeated scan sent no duplicates.")

assert connection.settings_dict["HOST"] == "video-qa-db"
assert connection.settings_dict["NAME"] == "qa"
assert settings.EMAIL_HOST == "video-qa-mail"
course_media.s3_client = requested_video_media.s3_client = S3Fixture
{f.__name__: f for f in (seed_off, seed_on, beat, validate, revoke_reviewer, verify_revocation)}[sys.argv[1]]()
