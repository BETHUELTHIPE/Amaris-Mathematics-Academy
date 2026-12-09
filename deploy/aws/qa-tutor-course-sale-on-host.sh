#!/usr/bin/env bash
set -euo pipefail
task="$1"
submission="$2"
object_key="$3"
expected_sha="$4"
title="$5"
[[ "$task" =~ ^[a-f0-9]{32}$ && "$submission" =~ ^[a-f0-9-]{36}$ && "$object_key" =~ ^academy-media/videos/[a-f0-9]{32}[.]mp4$ && "$expected_sha" =~ ^[a-f0-9]{64}$ && "$title" =~ ^qa-browser-video-[a-f0-9]{32}$ ]]
container="$(docker ps -q --filter "label=com.amazonaws.ecs.task-arn=arn:aws:ecs:eu-north-1:110156539003:task/amaris-ecs-staging/$task" --filter label=com.amazonaws.ecs.container-name=backend)"
if ! [[ "$container" =~ ^[a-f0-9]{12,64}$ ]]; then
  echo "BLOCK: exact healthy staging ECS task no longer resolves on this host" >&2
  exit 1
fi
docker exec -i "$container" python - "$submission" "$object_key" "$expected_sha" "$title" <<'PY'
import hashlib
import os
import sys
import traceback
from decimal import Decimal
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import parse_qs, unquote, urlsplit, urlunsplit
from urllib.request import Request, urlopen
from uuid import uuid4

for item in Path("/proc/1/environ").read_bytes().split(b"\0"):
    if item:
        key, _, value = os.fsdecode(item).partition("=")
        os.environ[key] = value

import django
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "amaris_cms.settings")
django.setup()
from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import connection, transaction
from django.test import Client, override_settings
from django.urls import reverse
from rest_framework.test import APIRequestFactory, force_authenticate
from content.authentication import SupabaseStudentPrincipal
from content.models import Course, CourseCategory, CourseModule, Enrollment, Lesson, Payment, StudentRecord, VideoAsset
from content.payment_models import Invoice, NotificationOutbox
from content.services.payments import _payfast_mode, create_checkout, process_payfast_notification
from content.student_views import StudentLessonView

profile="atyhhjwwxgzeurnwayay"
bucket="amaris-mathematics-academy-media-stage-110156539003-eu-north-1"
submission, object_key, expected_sha, title=sys.argv[1:]
stage="staging environment"
name="qa-course-"+uuid4().hex
try:
    db= urlsplit("//" + settings.DATABASES["default"]["HOST"])
    user=settings.DATABASES["default"]["USER"]
    assert settings.SUPABASE_PROJECT_REF == profile and connection.vendor == "postgresql"
    assert db.hostname == f"db.{profile}.supabase.co" or (db.hostname.endswith(".pooler.supabase.com") and user.endswith("."+profile))
    assert settings.ACADEMY_MEDIA_BUCKET == bucket and settings.ACADEMY_MEDIA_REGION == "eu-north-1"
    assert _payfast_mode()=="sandbox"
    assert settings.SESSION_ENGINE=="django.contrib.sessions.backends.db" or settings.SESSION_ENGINE=="django.contrib.sessions.backends.cached_db"
    caches={key:{"BACKEND":"django.core.cache.backends.locmem.LocMemCache","LOCATION":f"{name}-{key}"} for key in settings.CACHES}
    with override_settings(ALLOWED_HOSTS=["testserver"], CACHES=caches, EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend", CSRF_COOKIE_DOMAIN=None, CSRF_USE_SESSIONS=False), transaction.atomic():
        with connection.cursor() as cursor:
            cursor.execute("SET LOCAL idle_in_transaction_session_timeout = '120s'")
        stage="load this exact prior Chromium tutor upload"
        asset=VideoAsset.objects.select_related("submitted_by").get(pk=submission, title=title, aws_media_key=object_key)
        assert not asset.is_published and asset.submitted_by.username==title
        category=CourseCategory.objects.create(slug=name, name="Temporary QA category")
        course=Course.objects.create(category=category, slug=name, title="Temporary QA paid course", status=Course.Status.PUBLISHED, is_published=True, price=Decimal("450.00"))
        module=CourseModule.objects.create(course=course, title="QA Module", order=1, is_published=True)
        lesson=Lesson.objects.create(title="Protected QA lesson", slug="qa-video", module=module, video=asset, is_published=True, is_free_preview=False)
        paid,unpaid=[StudentRecord.objects.create(email=f"{name}-{tag}@example.test", supabase_user_id=uuid4(), first_name="QA", last_name=tag) for tag in ("buyer","unpaid")]

        def course_lesson(student):
            request=APIRequestFactory().get("/qa-lesson",secure=True)
            if student:
                force_authenticate(request,user=SupabaseStudentPrincipal(student=student,supabase_user_id=str(student.supabase_user_id),email=student.email))
            return StudentLessonView.as_view()(request,course_slug=course.slug,lesson_slug=lesson.slug)

        stage="synthetic checkout before settlement"
        checkout=create_checkout(student=paid,course=course,idempotency_key=name)
        assert checkout.gateway_url.startswith("https://sandbox.payfast.co.za/")
        assert checkout.fields["amount"]=="450.00"
        assert course_lesson(paid).status_code==404
        payment=Payment.objects.get(reference=checkout.payment_reference)
        assert payment.status==Payment.Status.PENDING and not payment.enrollment_id
        print("PASS: real course checkout service set the price and refused lesson access before settlement; no external payment request was sent.",flush=True)

        stage="synthetic verified callback and unpublished-asset gate"
        provider="qa-"+uuid4().hex
        payload={"m_payment_id":checkout.payment_reference,"pf_payment_id":provider,"payment_status":"COMPLETE",
                 "amount_gross":"450.00","custom_str1":str(paid.supabase_user_id),"custom_str2":course.slug,"signature":"local-fixture"}
        class SyntheticGateway:
            def verify_notification(self, data):
                return data == payload
        result=process_payfast_notification(payload,gateway=SyntheticGateway())
        assert result.accepted and not result.duplicate
        dup=process_payfast_notification(payload,gateway=SyntheticGateway())
        assert dup.accepted and dup.duplicate
        payment.refresh_from_db()
        assert payment.gateway_verified_at and payment.status==Payment.Status.PAID and payment.enrollment.status==Enrollment.Status.ACTIVE
        assert Invoice.objects.filter(payment=payment).count()==1 and NotificationOutbox.objects.filter(payment=payment).count()==1
        draft=course_lesson(paid)
        assert draft.status_code==200 and draft.data["lesson"]["video"] is None
        print("PASS: app processed one synthetic verified sale and ignored its replay. The enrolled buyer could not play the still-unpublished tutor clip.",flush=True)

        stage="CSRF-protected Django Admin publish action"
        moderator=get_user_model().objects.create_user(username=name, is_staff=True, is_superuser=True)
        client=Client(enforce_csrf_checks=True)
        client.force_login(moderator,backend="django.contrib.auth.backends.ModelBackend")
        endpoint=reverse("admin:content_videoasset_changelist")
        page=client.get(endpoint,{"q":title},secure=True)
        assert page.status_code==200 and "csrftoken" in client.cookies
        token=client.cookies["csrftoken"].value
        action={"action":"publish_selected","_selected_action":[str(asset.pk)],"index":"0","select_across":"0"}
        assert client.post(endpoint,action,secure=True,HTTP_REFERER=f"https://testserver{endpoint}").status_code==403
        result=client.post(endpoint,action,secure=True,HTTP_REFERER=f"https://testserver{endpoint}",HTTP_X_CSRFTOKEN=token)
        assert result.status_code==302
        asset.refresh_from_db()
        assert asset.is_published and asset.publish_at
        print("PASS: real Django Admin selection action published this clip only with a valid CSRF token.",flush=True)

        stage="buyer-only private S3 playback and seek"
        assert course_lesson(None).status_code in (401,403)
        Enrollment.objects.create(student=unpaid,course=course,status=Enrollment.Status.ACTIVE)
        assert course_lesson(unpaid).status_code==404
        lesson_response=course_lesson(paid)
        assert lesson_response.status_code==200
        playback=urlsplit(lesson_response.data["lesson"]["video"]["playback_url"])
        assert playback.scheme=="https" and playback.hostname==f"{bucket}.s3.eu-north-1.amazonaws.com"
        assert unquote(playback.path.lstrip("/"))==object_key
        assert parse_qs(playback.query).get("X-Amz-Expires")==["600"]
        with urlopen(playback.geturl(),timeout=12) as response:
            clip=response.read(20000)
            assert response.headers.get_content_type()=="video/mp4" and hashlib.sha256(clip).hexdigest()==expected_sha
        with urlopen(Request(playback.geturl(),headers={"Range":"bytes=0-15"}),timeout=12) as response:
            assert response.status==206 and response.read(17)==clip[:16]
        try:
            with urlopen(urlunsplit(playback._replace(query="")),timeout=12):
                raise AssertionError("unexpected unsigned success")
        except HTTPError as err:
            assert err.code==403
        print("PASS: verified buyer alone can stream the exact tutor-uploaded private MP4, including HTTP 206 seek. Unpaid enrollment, anonymous API access and unsigned S3 access denied.",flush=True)
        transaction.set_rollback(True)
    assert not Course.objects.filter(slug=name).exists()
    assert not Payment.objects.filter(reference=checkout.payment_reference).exists()
    assert not get_user_model().objects.filter(username=name).exists()
    assert not VideoAsset.objects.get(pk=submission).is_published
    print("PASS: course, admin, settlement, and queued notification fully rolled back. Original browser asset unchanged and still awaiting review.",flush=True)
except Exception as err:
    tb=traceback.extract_tb(err.__traceback__)[-1]
    print(f"BLOCK: {stage} ({type(err).__name__}, {Path(tb.filename).name}:{tb.lineno}); omitted sensitive context.",file=sys.stderr,flush=True)
    raise SystemExit(1) from None
PY
