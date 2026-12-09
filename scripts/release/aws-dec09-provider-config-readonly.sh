#!/usr/bin/env bash
set -euo pipefail
backend="$(docker ps -q --filter label=com.amazonaws.ecs.container-name=backend --filter label=com.amazonaws.ecs.task-definition-family=amaris-ecs-staging-alb-web)"
[[ "$backend" =~ ^[a-f0-9]{12,64}$ ]]
docker exec -i "$backend" python - <<'PY'
import os
from pathlib import Path
from datetime import timedelta
for pair in Path("/proc/1/environ").read_bytes().split(b"\0"):
    if b"=" in pair:
        name, value = pair.split(b"=", 1)
        os.environ[os.fsdecode(name)] = os.fsdecode(value)
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "amaris_cms.settings")
import django
django.setup()
from django.conf import settings
from django.db import connection, transaction
from django.utils import timezone
from content.models import LiveClassBooking
from content.payment_models import PaymentWebhookEvent
from content.services import paystack
from content.services.live_classes import _public_urls
from content.services.payments import _payfast_mode, _payfast_credentials
from content.tutor_academic_models import TutorAcademicRecord
from content.zoom_attendance_views import meeting_id

assert settings.SUPABASE_PROJECT_REF == "atyhhjwwxgzeurnwayay"
assert _payfast_mode() == "sandbox", "Refusing a non-sandbox request context"
assert _public_urls()[2] == "https://16.171.164.5/api/v1/payfast/itn/"
print("QA_PAYFAST: sandbox mode confirmed; verified staging ITN URL; no live request made.")
print("QA_PAYFAST_MERCHANT_FIELDS_PRESENT:", [bool(x) for x in _payfast_credentials()])
assert paystack.mode() == "test", "Refusing non-test Paystack context"
names = (
    "PAYSTACK_WEBHOOK_SECRET", "ZOOM_ATTENDANCE_ACCOUNT_ID", "ZOOM_ATTENDANCE_WEBHOOK_SECRET",
)
print("QA_PAYSTACK: test mode; checkout enabled:", paystack.checkout_enabled())
print("QA_PAYSTACK: runtime test API key present:", bool(paystack._configured_key()))
print("QA_PAYSTACK: runtime modern signing configuration present:", os.getenv(names[0], "").startswith("whsec_"))
print("QA_ZOOM: attendance account and webhook signing configuration present:", [bool(os.getenv(x)) for x in names[1:]])
with transaction.atomic():
    with connection.cursor() as cursor:
        cursor.execute("SET TRANSACTION READ ONLY")
    recent = timezone.now() - timedelta(days=7)
    print("QA_ZOOM: recent attendance rows:", TutorAcademicRecord.objects.filter(zoom_joined_at__gte=recent).count())
    print("QA_ZOOM: total attendance rows:", TutorAcademicRecord.objects.filter(zoom_joined_at__isnull=False).count())
    future_bookings = LiveClassBooking.objects.filter(
        status=LiveClassBooking.Status.CONFIRMED,
        gateway_verified_at__isnull=False,
        slot__starts_at__gte=timezone.now(),
    ).values_list("slot__zoom_join_url", flat=True).iterator()
    print("QA_ZOOM: upcoming gateway-verified bookings with a real Zoom URL:", sum(bool(meeting_id(url)) for url in future_bookings))
    print("QA_PROVIDER: payment event rows in staging, last seven days (all modes not inferred):", PaymentWebhookEvent.objects.filter(created_at__gte=recent).count())
PY
