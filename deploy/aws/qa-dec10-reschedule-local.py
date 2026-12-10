"""Local Supabase Auth, PostgreSQL and browser fixtures only; no provider calls."""
import json
import os
import secrets
import sys
from datetime import timedelta
from pathlib import Path
from urllib.request import Request, urlopen

import django

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "amaris_cms.settings")
django.setup()

from django.contrib.auth import get_user_model
from django.utils import timezone

from content.models import LiveClassBooking, StudentRecord, StudentRescheduleRequest, TutorAvailabilitySlot


def identity(name, key):
    email = f"qa-reschedule-{name}@example.test"
    password = secrets.token_urlsafe(36)
    with urlopen(Request(
        "http://127.0.0.1:54321/auth/v1/admin/users",
        data=json.dumps({"email": email, "password": password, "email_confirm": True,
                         "user_metadata": {"first_name":"QA", "last_name":"Student"}}).encode(),
        headers={"apikey": key, "Authorization": f"Bearer {key}", "Content-Type":"application/json"},
    ), timeout=15) as response:
        id_ = json.load(response)["id"]
    return {"email":email, "password":password, "id":id_}


target = Path(os.environ["QA_RESCHEDULE_FIXTURE"])
if sys.argv[1] == "seed":
    assert os.environ["SUPABASE_URL"] == "http://127.0.0.1:54321"
    assert os.environ["DATABASE_URL"] == "postgres://ci:ci@127.0.0.1:5432/amaris_ci"
    actors = {role: identity(role, os.environ["QA_AUTH_ADMIN_KEY"]) for role in ("owner", "other")}
    student = StudentRecord.objects.create(supabase_user_id=actors["owner"]["id"], email=actors["owner"]["email"],
                                          first_name="QA", last_name="Student")
    StudentRecord.objects.create(supabase_user_id=actors["other"]["id"], email=actors["other"]["email"],
                                 first_name="QA", last_name="Student")
    tutor = get_user_model().objects.create_user("local-qa-reschedule-tutor", first_name="Isolated", last_name="Tutor")
    now = timezone.now()

    def save_slot(days, url):
        start = now + timedelta(days=days)
        return TutorAvailabilitySlot.objects.create(tutor=tutor, programme="caps", subject="mathematics", level="Grade 12",
                                                   starts_at=start, ends_at=start + timedelta(hours=1), zoom_join_url=url)

    original = save_slot(4, "https://zoom.example.test/j/10000000000")
    proposed = save_slot(6, "https://zoom.example.test/j/20000000000")
    booking = LiveClassBooking.objects.create(
        reference="LCB-ISOLATED-RESCHEDULE", idempotency_key="local-reschedule-test", student=student,
        slot=original, programme="caps", subject="mathematics", level="Grade 12", topic="Isolated algebra",
        amount=250, currency="ZAR", status="confirmed", paid_at=now, gateway_verified_at=now,
        provider_reference="ISOLATED-PROVIDER", invoice_number="INV-ISOLATED-RESCHEDULE",
        confirmation_sent_at=now, reminder_sent_at=now,
    )
    with target.open("x") as file:
        json.dump({"actors":actors, "booking":booking.reference, "slot":original.pk, "proposed":proposed.pk,
                   "reminder":now.isoformat(), "zoom":original.zoom_join_url, "invoice":booking.invoice_number}, file)
elif sys.argv[1] == "verify":
    fixture = json.loads(target.read_text())
    booking = LiveClassBooking.objects.get(reference=fixture["booking"])
    assert booking.slot_id == fixture["slot"]
    assert booking.slot.zoom_join_url == fixture["zoom"]
    assert booking.reminder_sent_at.isoformat() == fixture["reminder"]
    assert booking.invoice_number == fixture["invoice"] and booking.provider_reference == "ISOLATED-PROVIDER"
    request = StudentRescheduleRequest.objects.get(booking=booking)
    assert request.cancelled_at and request.requested_slot_id == fixture["proposed"]
    print("PASS: actual browser request/cancel persisted; original timing, invoice, payment, reminder and Zoom link were unchanged.")
else:
    raise SystemExit("Unsupported mode")
