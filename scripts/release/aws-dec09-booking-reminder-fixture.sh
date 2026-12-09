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
    recipient = _booking_admin_email().lower()
    assert recipient.endswith("@gmail.com") and recipient.split("@")[0].split("+")[0].replace(".", "") == mailbox.split("@")[0]
    assert not any(os.getenv(var, "").lower() in {"1", "true"} for var in ("AWS_SNS_BOOKING_SMS_ENABLED", "BOOKING_SMS_ENABLED"))
    with transaction.atomic():
        tutor = get_user_model().objects.create_user(
            username=slug, first_name="Staging Reminder QA", last_name=identifier,
            email="bethuelmoukangwe8+amaris-tutor-" + identifier + "@gmail.com",
        )
        start = (timezone.now() + timedelta(hours=5)).replace(second=0, microsecond=0)
        slot = TutorAvailabilitySlot.objects.create(
            tutor=tutor, programme="caps", subject="mathematics", level="Grade 12",
            starts_at=start, ends_at=start + timedelta(hours=1), is_active=True,
            zoom_join_url="https://zoom.example.test/j/00000000000",
        )
        print("QA_SLOT_ID:" + str(slot.pk))
elif action == "prime":
    booking = owned_booking(args[0])
    assert booking.gateway_verified_at and booking.paid_at and booking.status == "confirmed"
    assert booking.confirmation_sent_at and not booking.reminder_sent_at
    assert booking.slot.zoom_join_url == "https://zoom.example.test/j/00000000000"
    start = (timezone.now() + timedelta(minutes=18)).replace(second=0, microsecond=0)
    assert TutorAvailabilitySlot.objects.filter(pk=booking.slot_id, tutor__username=slug).update(
        starts_at=start, ends_at=start + timedelta(hours=1), is_active=False,
    ) == 1
    print("PASS: the isolated sandbox-paid booking entered the 30-minute reminder window with a synthetic Zoom link.")
elif action == "state":
    booking = owned_booking(args[0])
    print("QA_CONFIRMATION:" + ("sent" if booking.confirmation_sent_at else "pending"))
    print("QA_REMINDER:" + (str(int(booking.reminder_sent_at.timestamp())) if booking.reminder_sent_at else "pending"))
elif action == "cleanup":
    slots = TutorAvailabilitySlot.objects.filter(tutor__username=slug)
    slots.update(is_active=False)
    LiveClassBooking.objects.filter(slot__in=slots, student__email=email).update(status=LiveClassBooking.Status.CANCELLED)
    print("Disposed staging test slot. Sandbox transaction records retained.")
else:
    raise ValueError("Unsupported isolated staging fixture operation.")
PY
