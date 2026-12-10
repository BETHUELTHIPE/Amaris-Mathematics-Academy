#!/usr/bin/env bash
set -euo pipefail
backend="$(docker ps -q --filter label=com.amazonaws.ecs.container-name=backend --filter label=com.amazonaws.ecs.task-definition-family=amaris-ecs-staging-alb-web)"
[[ "$backend" =~ ^[a-f0-9]{12,64}$ ]]
test "$(docker inspect --format '{{.Config.Image}}' "$backend" | cut -d@ -f2)" = 'sha256:1e0784e76c3414081278edb11b15a769a41f10851846ac626326eecf211640a1'
frontend_digest='sha256:9c168fd1861c84dcce5634d1f905b3fd0051f1227d8350d81119a5900bbad488'
mapfile -t web_containers < <(docker ps -q --filter label=com.amazonaws.ecs.task-definition-family=amaris-ecs-staging-alb-web)
[[ "${#web_containers[@]}" -gt 0 ]]
docker inspect --format '{{.Config.Image}}' "${web_containers[@]}" | grep -qF "@$frontend_digest"
docker exec -i "$backend" python - "$@" <<'PY'
import os
import re
import sys
from decimal import Decimal
from pathlib import Path
for pair in Path("/proc/1/environ").read_bytes().split(b"\0"):
    if b"=" in pair:
        name, value = pair.split(b"=",1)
        os.environ[os.fsdecode(name)] = os.fsdecode(value)
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "amaris_cms.settings")
import django
django.setup()
from django.conf import settings
from django.db import transaction
from content.models import Course, CourseCategory, CourseModule, Lesson, Payment
from content.payment_models import PaymentWebhookEvent
from content.services.live_classes import _public_urls
from content.services.payments import _payfast_mode

action, identifier, *args = sys.argv[1:]
assert re.fullmatch(r"[0-9]+-[0-9]+", identifier)
assert settings.SUPABASE_PROJECT_REF == "atyhhjwwxgzeurnwayay"
assert _payfast_mode() == "sandbox"
assert _public_urls()[2] == "https://16.171.164.5/api/v1/payfast/itn/"
slug = "amaris-qa-" + identifier
email = "buyer-" + identifier + "@amaris-payfast-qa.invalid"
if action == "preflight":
    print("PASS: exact AWS ECS staging backend, isolated project, Sandbox mode and staging ITN confirmed.")
elif action == "prepare":
    with transaction.atomic():
        category, _ = CourseCategory.objects.get_or_create(slug="staging-qa-only", defaults={"name":"AWS staging QA"})
        course=Course.objects.create(category=category, slug=slug, title="Amaris staging sandbox test "+identifier,
            short_description="Disposable sandbox test course.", description="Staging acceptance fixture.",
            curriculum="CAPS", academic_level="Grade 12", price="5.00", status=Course.Status.PUBLISHED)
        module=CourseModule.objects.create(course=course,title="Test module",order=1,is_published=True)
        Lesson.objects.create(module=module,slug="fixture-lesson",title="Acceptance lesson",order=1,is_published=True)
elif action == "order-count":
    print("QA_ORDER_COUNT:" + str(Payment.objects.filter(course__slug=slug, student__email=email).count()))
elif action == "payment-state":
    payment = Payment.objects.get(reference=args[0],course__slug=slug,student__email=email)
    events = PaymentWebhookEvent.objects.filter(provider="payfast",local_reference=payment.reference)
    verified = events.filter(verified_at__isnull=False,processed_at__isnull=False,
        provider_reference=payment.provider_reference).exists() if payment.provider_reference else False
    print("QA_PAYMENT:" + payment.status)
    print("QA_SETTLED:" + ("yes" if verified and payment.amount==Decimal("5.00") and payment.currency=="ZAR"
        and payment.paid_at and payment.gateway_verified_at and payment.status=="paid" else "no"))
elif action == "cleanup":
    Course.objects.filter(slug=slug).update(status=Course.Status.ARCHIVED,is_published=False)
    assert not Course.objects.filter(slug=slug,is_published=True).exists()
    print("Disposed staging test listings. Sandbox ledger and invoice evidence retained.")
else:
    raise ValueError("Unsupported isolated staging fixture operation.")
PY
