#!/usr/bin/env bash
set -euo pipefail
backend="$(docker ps -q --filter label=com.amazonaws.ecs.container-name=backend --filter label=com.amazonaws.ecs.task-definition-family=amaris-ecs-staging-alb-web)"
[[ "$backend" =~ ^[a-f0-9]{12,64}$ ]]
docker exec -i "$backend" python - "$@" <<'PY'
import base64
import os
import re
import sys
from datetime import timedelta
from pathlib import Path
from urllib.parse import urlsplit

for pair in Path("/proc/1/environ").read_bytes().split(b"\0"):
    if b"=" in pair:
        name, value = pair.split(b"=", 1)
        os.environ[os.fsdecode(name)] = os.fsdecode(value)
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "amaris_cms.settings")
import django
django.setup()

from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import transaction
from django.utils import timezone
from content.models import Course, CourseCategory, CourseModule, Lesson, LiveClassBooking, Payment, TutorAvailabilitySlot, VideoAsset
from content.payment_models import NotificationOutbox, PaymentWebhookEvent
from content.services.course_media import s3_client
from content.services.live_classes import _public_urls
from content.services.payments import _payfast_mode
from content.tasks import _booking_admin_email
from content.tutor_academic_models import TutorAcademicRecord

action, identifier, *args = sys.argv[1:]
assert re.fullmatch(r"[0-9]+-[0-9]+", identifier)
assert settings.SUPABASE_PROJECT_REF == "atyhhjwwxgzeurnwayay"
assert _payfast_mode() == "sandbox"
assert _public_urls()[2] == "https://16.171.164.5/api/v1/payfast/itn/"
slug = "amaris-qa-" + identifier
key = "academy-media/videos/staging/" + slug + ".mp4"
mailbox = "bethuelmoukangwe8@gmail.com"
email = "bethuelmoukangwe8+amaris-live-" + identifier + "@gmail.com"

def owned_booking(reference):
    return LiveClassBooking.objects.select_related("slot", "student").get(
        reference=reference, student__email=email, slot__tutor__username=slug,
    )

if action == "prepare":
    assert len(args) == 1
    body = base64.urlsafe_b64decode(args[0] + '=' * (-len(args[0]) % 4))
    assert body[4:8] == b"ftyp" and len(body) < 15000
    assert settings.ACADEMY_MEDIA_BUCKET.startswith("amaris-") and "stag" in settings.ACADEMY_MEDIA_BUCKET
    s3_client().put_object(Bucket=settings.ACADEMY_MEDIA_BUCKET, Key=key, Body=body, ContentType="video/mp4", ServerSideEncryption="AES256")
    print("PASS: private MP4 test fixture published to AWS staging media storage.")
    with transaction.atomic():
        category, _ = CourseCategory.objects.get_or_create(slug="staging-qa-only", defaults={"name": "AWS staging QA"})
        course = Course.objects.create(
            category=category, slug=slug, title="Amaris staging course " + identifier,
            short_description="Disposable AWS staging sandbox test.", description="Staging acceptance fixture.",
            curriculum="CAPS", academic_level="Grade 12", price="5.00", status=Course.Status.PUBLISHED,
        )
        module = CourseModule.objects.create(course=course, title="Test module", order=1, is_published=True)
        video = VideoAsset.objects.create(title=slug, provider=VideoAsset.Provider.S3, aws_media_key=key, duration_seconds=1, is_published=True)
        Lesson.objects.create(module=module, slug="fixture-lesson", title="Acceptance lesson", order=1, is_published=True, video=video)
        recipient = _booking_admin_email().lower()
        if not recipient.endswith("@gmail.com") or recipient.split("@")[0].split("+")[0].replace(".", "") != mailbox.split("@")[0]:
            print("QA_SLOT_ID:0")
            print("Booking omitted because the staging admin mailbox is outside the connected test inbox.")
        elif any(os.getenv(var) for var in ("AWS_SNS_BOOKING_SMS_ENABLED", "BOOKING_SMS_ENABLED") if os.getenv(var, "").lower() in {"1", "true"}):
            print("QA_SLOT_ID:0")
            print("Booking omitted to avoid sending SMS outside the acceptance inbox.")
        else:
            tutor = get_user_model().objects.create_user(
                username=slug, first_name="Staging QA", last_name=identifier,
                email="bethuelmoukangwe8+amaris-tutor-" + identifier + "@gmail.com",
            )
            start = (timezone.now() + timedelta(hours=5)).replace(second=0, microsecond=0)
            slot = TutorAvailabilitySlot.objects.create(
                tutor=tutor, programme="caps", subject="mathematics", level="Grade 12",
                starts_at=start, ends_at=start + timedelta(hours=1), is_active=True,
                zoom_join_url="https://zoom.example.test/j/00000000000",
            )
            print("QA_SLOT_ID:" + str(slot.pk))
elif action == "assign-homework":
    booking = owned_booking(args[0])
    assert booking.gateway_verified_at and booking.paid_at and booking.status == "confirmed"
    TutorAcademicRecord.objects.get_or_create(
        booking=booking, defaults={"recorded_by":booking.slot.tutor, "homework":"assigned"},
    )
    print("PASS: assigned homework to the sandbox-paid QA booking.")
elif action == "booking-state":
    booking = owned_booking(args[0])
    record = TutorAcademicRecord.objects.get(booking=booking)
    print("QA_HOMEWORK:" + ("replicated" if record.homework_primary_at and record.homework_backup_at else "pending"))
    print("QA_BOOKING_MAIL:" + ("all" if booking.confirmation_sent_at and booking.tutor_confirmation_sent_at and booking.admin_confirmation_sent_at else "pending"))
elif action == "payment-state":
    payment = Payment.objects.get(reference=args[0], course__slug=slug, student__email=email)
    print("QA_PAYMENT:" + payment.status)
    for event in PaymentWebhookEvent.objects.filter(local_reference=payment.reference).order_by("-created_at")[:4]:
        print("QA_GATEWAY_EVENT:" + event.state + ":" + (event.last_error_code or "none"))
    print("QA_RECEIPT:" + ("sent" if NotificationOutbox.objects.filter(payment=payment, status="sent").exists() else "pending"))
elif action == "cleanup":
    Course.objects.filter(slug=slug).update(status=Course.Status.ARCHIVED, is_published=False)
    TutorAvailabilitySlot.objects.filter(tutor__username=slug).update(is_active=False)
    try:
        if settings.ACADEMY_MEDIA_BUCKET.startswith("amaris-") and "stag" in settings.ACADEMY_MEDIA_BUCKET:
            s3_client().delete_object(Bucket=settings.ACADEMY_MEDIA_BUCKET, Key=key)
    except Exception as error:
        print("Test media cleanup needs its staging bucket owner:", type(error).__name__)
    print("Disposed staging test listings. Sandbox transaction and invoice records were retained.")
else:
    raise ValueError("Unsupported isolated staging fixture operation.")
PY
