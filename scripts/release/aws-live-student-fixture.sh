#!/usr/bin/env bash
set -euo pipefail
backend="$(docker ps -q --filter label=com.amazonaws.ecs.container-name=backend --filter label=com.amazonaws.ecs.task-definition-family=amaris-ecs-staging-alb-web)"
[[ "$backend" =~ ^[a-f0-9]{12,64}$ ]]
test "$(docker inspect --format '{{.Config.Image}}' "$backend" | cut -d@ -f2)" = 'sha256:ce28a7b176e2858e2919ceed5690ccda30990236d0591d59d87348779994071c'
docker exec -i "$backend" python - "$@" <<'PY'
import os
import re
import sys
from decimal import Decimal
from pathlib import Path
eligible=[]
for base in Path("/proc").iterdir():
    if not base.name.isdecimal() or int(base.name)==os.getpid():
        continue
    try:
        args=(base/"cmdline").read_bytes().split(b"\0")[:4]
        if any(b"/gunicorn" in arg or b"gunicorn: " in arg for arg in args):
            eligible.append((int(base.name),base))
    except OSError:
        continue
assert eligible,"Current Django process missing"
_, base=min(eligible)
os.environb.clear()
os.environb.update(x.split(b"=",1) for x in (base/"environ").read_bytes().split(b"\0") if b"=" in x)
os.chdir(os.readlink(base/"cwd"))
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "amaris_cms.settings")
import django
django.setup()
from django.conf import settings
from django.db import transaction
from content.models import Course, CourseCategory, CourseModule, Lesson, Payment, StudentRecord
from content.payment_models import PaymentWebhookEvent
from content.services.live_classes import _public_urls
from content.services.payments import _payfast_mode

action, identifier, *args = sys.argv[1:]
assert re.fullmatch(r"[0-9]+-[0-9]+", identifier)
db=settings.DATABASES["default"]
ref="atyhhjwwxgzeurnwayay"
assert db["ENGINE"]=="django.db.backends.postgresql"
assert db["HOST"]==f"db.{ref}.supabase.co" or (db["HOST"].endswith(".pooler.supabase.com") and db["USER"].endswith("."+ref))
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
elif action == "payment-state":
    payment = Payment.objects.get(reference=args[0],course__slug=slug,student__email=email)
    events = PaymentWebhookEvent.objects.filter(provider="payfast",local_reference=payment.reference)
    verified = events.filter(verified_at__isnull=False,processed_at__isnull=False,
        provider_reference=payment.provider_reference).exists() if payment.provider_reference else False
    print("QA_PAYMENT:" + payment.status)
    print("QA_SETTLED:" + ("yes" if verified and payment.amount==Decimal("5.00") and payment.currency=="ZAR"
        and payment.paid_at and payment.gateway_verified_at and payment.status=="paid" else "no"))
elif action in ("tracker-pending","tracker-paid"):
    import uuid
    from django.contrib.auth import get_user_model
    from django.test import Client
    payment = Payment.objects.get(reference=args[0],course__slug=slug,student__email=email)
    expected="Payment verified" if action=="tracker-paid" else "No current verified payment"
    with transaction.atomic():
        username="qa-course-tracker-"+uuid.uuid4().hex
        admin=get_user_model().objects.create_superuser(username)
        client=Client()
        route="/admin/monitoring/student-workflows/course-orders/"
        opts={"HTTP_HOST":"16.171.164.5","secure":True}
        assert client.get(route,**opts).status_code==302
        client.force_login(admin)
        reply=client.get(route,{"fragment":"1"},**opts)
        assert reply.status_code==200 and "no-store" in reply["Cache-Control"] and reply["X-Amaris-Workflow-Fragment"]=="1"
        rows=re.findall(r"<tr(?:\s[^>]*)?>.*?</tr>",reply.content.decode(),flags=re.S)
        assert any(payment.reference in row and expected in row for row in rows)
        if action=="tracker-paid":
            result=client.get("/admin/monitoring/student-workflows/course-progress/",{"fragment":"1"},**opts)
            assert result.status_code==200
            rows=re.findall(r"<tr(?:\s[^>]*)?>.*?</tr>",result.content.decode(),flags=re.S)
            assert any(payment.course.title in row and "Paid course access enabled" in row for row in rows)
        transaction.set_rollback(True)
    assert not get_user_model().objects.filter(username=username).exists()
    print("PASS: Staging Admin tracker renders the exact disposable " + action + " purchase and permissions.")
elif action == "cleanup":
    Course.objects.filter(slug=slug).update(status=Course.Status.ARCHIVED,is_published=False)
    assert not Course.objects.filter(slug=slug,is_published=True).exists()
    StudentRecord.objects.filter(email__in=[email,"other-"+identifier+"@amaris-payfast-qa.invalid"]).update(is_active=False)
    print("Disposed staging test listing and disabled exact test profiles. Sandbox audit ledger and invoice retained.")
else:
    raise ValueError("Unsupported isolated staging fixture operation.")
PY