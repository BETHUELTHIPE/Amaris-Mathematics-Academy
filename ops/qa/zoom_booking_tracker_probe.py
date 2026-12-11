import datetime, hashlib, hmac, json, os, re, time, uuid
from pathlib import Path
from unittest.mock import Mock

roots=[]
for p in Path("/proc").iterdir():
    if not p.name.isdecimal():
        continue
    try:
        args=(p/"cmdline").read_bytes().split(b"\0")
        if any(b"/gunicorn" in a or b"gunicorn: " in a for a in args[:4]):
            roots.append((int(p.name),p))
    except OSError:
        pass
assert roots
p=min(roots)[1]
env=dict(x.split(b"=",1) for x in (p/"environ").read_bytes().split(b"\0") if b"=" in x)
os.environb.update(env)
os.chdir(os.readlink(p/"cwd"))
os.environ.setdefault("DJANGO_SETTINGS_MODULE","amaris_cms.settings")

import django
from django.conf import settings
from django.db import connection, transaction
from django.test import Client, override_settings
from django.urls import reverse
from django.utils import timezone
django.setup()
from django.contrib.auth import get_user_model
from rest_framework.test import APIClient
from content.authentication import SupabaseStudentPrincipal
from content.models import LiveClassBooking, StudentRecord, TutorAvailabilitySlot
from content.services.live_classes import process_live_class_notification
from content.services.payments import _payfast_mode
from content.tutor_academic_models import TutorAcademicRecord
from content.zoom_attendance_views import tutor_presence_enabled, meeting_id

ref="atyhhjwwxgzeurnwayay"
conf=settings.DATABASES["default"]
host,user=str(conf["HOST"]),str(conf["USER"])
assert conf["ENGINE"]=="django.db.backends.postgresql"
assert host==f"db.{ref}.supabase.co" or (host.endswith(".pooler.supabase.com") and user.lower().endswith("."+ref))
mode=_payfast_mode()
secret=os.getenv("ZOOM_ATTENDANCE_WEBHOOK_SECRET","")
account=os.getenv("ZOOM_ATTENDANCE_ACCOUNT_ID","")
print("STAGE_PROVIDER_MODE",mode,"ZOOM_WEBHOOK_CONFIGURED",bool(secret and account),"TUTOR_PRESENCE_ENABLED",tutor_presence_enabled(),flush=True)
assert not tutor_presence_enabled()
for env_name in ("ZOOM_ACCOUNT_ID","ZOOM_CLIENT_ID","ZOOM_CLIENT_SECRET"):
    print("ZOOM_SCHEDULING_ENV_PRESENT",env_name,bool(os.getenv(env_name)),flush=True)
with transaction.atomic():
    with connection.cursor() as cursor:
        cursor.execute("SET TRANSACTION READ ONLY")
        cursor.execute("SET LOCAL statement_timeout = '4s'")
    upcoming=LiveClassBooking.objects.filter(status=LiveClassBooking.Status.CONFIRMED,gateway_verified_at__isnull=False,slot__starts_at__gte=timezone.now()).select_related("slot").order_by("slot__starts_at")
    print("UPCOMING_ZOOM_CONFIRMED_SAMPLE",sum(bool(meeting_id(x.slot.zoom_join_url)) for x in upcoming[:31]),"SAMPLE_LIMIT",31,flush=True)
    print("RECORDED_ZOOM_ATTENDANCE_EXISTS",TutorAcademicRecord.objects.filter(zoom_joined_at__isnull=False).exists(),flush=True)
    transaction.set_rollback(True)

if os.environ.get("QA_READ_ONLY")=="1":
    raise SystemExit(0)
assert mode=="sandbox","Live payment configuration prohibited"
k="qa-Zoom-"+uuid.uuid4().hex
r=f"LCB-{k}"
stub_cache={alias: {"BACKEND":"django.core.cache.backends.locmem.LocMemCache","LOCATION":f"{k}-{alias}"} for alias in settings.CACHES}
request={"secure":True,"HTTP_HOST":"16.171.164.5"}
with override_settings(CACHES=stub_cache, EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend"), transaction.atomic():
    with connection.cursor() as cursor:
        cursor.execute("SET LOCAL statement_timeout = '5s'")
        cursor.execute("SET LOCAL lock_timeout = '2s'")
    users=get_user_model().objects
    tutor=users.create_user(username=k,first_name="QA",last_name="Tutor",email=k+"-tutor@example.test")
    student=StudentRecord.objects.create(supabase_user_id=uuid.uuid4(),email=k+"-student@example.test",first_name="Synthetic",last_name="Learner")
    stranger=StudentRecord.objects.create(supabase_user_id=uuid.uuid4(),email=k+"-other@example.test",first_name="Synthetic",last_name="Stranger")
    admin=users.create_superuser(username=k+"-admin")
    start=timezone.now()+datetime.timedelta(hours=1)
    mid=str(uuid.uuid4().int)[:11]
    zoom=f"https://zoom.us/j/{mid}"
    slot=TutorAvailabilitySlot.objects.create(tutor=tutor,programme="caps",subject="mathematics",level="Grade 12",starts_at=start,ends_at=start+datetime.timedelta(hours=1),zoom_join_url=zoom,is_active=True)
    api=APIClient()
    other=APIClient()
    for c,s in ((api,student),(other,stranger)):
        c.force_authenticate(user=SupabaseStudentPrincipal(s,str(s.supabase_user_id),s.email))
    public=Client()
    listing=public.get(reverse("live-class-slots"), {"programme":"caps","subject":"mathematics","level":"Grade 12"},**request)
    assert listing.status_code==200
    assert zoom.encode() not in listing.content
    assert any(entry["id"]==slot.pk for entry in listing.json())
    new=api.post(reverse("live-class-checkout"),{"slot_id":slot.pk,"topic":"Synthetic differential calculus","idempotency_key":k},format="json",**request)
    assert new.status_code==201, f"Checkout status {new.status_code}"
    assert new.json()["test_mode"] is True
    assert new.json()["booking_reference"]==r
    booking=LiveClassBooking.objects.get(reference=r)
    receipt=reverse("live-class-booking-status",args=[r])
    pending=api.get(receipt,**request)
    assert pending.status_code==200 and not pending.json()["zoom_join_url"]
    data={"m_payment_id":r,"pf_payment_id":"mock-"+k,"payment_status":"COMPLETE","amount_gross":str(booking.amount),"custom_str1":str(student.supabase_user_id),"custom_str2":r}
    verifier=Mock()
    verifier.verify_notification.return_value=True
    assert not process_live_class_notification(dict(data,amount_gross="1"),gateway=verifier).accepted
    outcome=process_live_class_notification(data,gateway=verifier)
    assert outcome.accepted and outcome.payment_status=="confirmed"
    assert process_live_class_notification(data,gateway=verifier).duplicate
    confirmed=api.get(receipt,**request)
    assert confirmed.status_code==200 and confirmed.json()["zoom_join_url"]==zoom
    assert confirmed.json()["invoice_number"].startswith("INV-LIVE-")
    assert other.get(receipt,**request).status_code==404
    monitor=Client()
    monitor.force_login(admin)
    dashboard=reverse("admin:amaris_student_workflow_detail",args=["bookings"])
    rendered=monitor.get(dashboard,{"fragment":"1"},**request)
    assert rendered.status_code==200 and r.encode() in rendered.content and b"Payment verified" in rendered.content
    assert zoom.encode() not in rendered.content
    print("PASS_RUNTIME_BOOKING_AND_ADMIN_SANDBOX_CHECKOUT_MOCK_GATEWAY",flush=True)

    assert secret and account, "Live runtime Zoom attendance configuration unavailable"
    # Advance only this uncommitted fixture into an active slot.
    now=timezone.now()-datetime.timedelta(minutes=1)
    TutorAvailabilitySlot.objects.filter(pk=slot.pk).update(starts_at=now,ends_at=now+datetime.timedelta(hours=1))
    raw=json.dumps({"event":"meeting.participant_joined","payload":{"account_id":account,"object":{"id":mid,"participant":{"email":student.email,"join_time":now.isoformat()}}}}).encode()
    stamp=str(int(time.time()))
    signed="v0="+hmac.new(secret.encode(),b"v0:"+stamp.encode()+b":"+raw,hashlib.sha256).hexdigest()
    hook=reverse("zoom-attendance-webhook")
    assert public.post(hook,raw,content_type="application/json",**request).status_code==403
    for i in range(2):
        assert public.post(hook,raw,content_type="application/json",HTTP_X_ZM_REQUEST_TIMESTAMP=stamp,HTTP_X_ZM_SIGNATURE=signed,**request).status_code==204
    record=TutorAcademicRecord.objects.get(booking=booking)
    assert record.zoom_joined_at==now and record.attendance=="attended"
    report=reverse("admin:amaris_student_workflow_detail",args=["academic"])
    page=monitor.get(report,{"fragment":"1"},**request)
    assert page.status_code==200 and r.encode() in page.content and b"Zoom join recorded" in page.content
    print("PASS_RUNTIME_SIGNED_SYNTHETIC_ZOOM_ATTENDANCE_ADMIN_REFRESH",flush=True)
    transaction.set_rollback(True)
assert not LiveClassBooking.objects.filter(reference=r).exists()
assert not StudentRecord.objects.filter(email__startswith=k).exists()
assert not get_user_model().objects.filter(username__startswith=k).exists()
print("PASS_SYNTHETIC_FIXTURE_CLEAN_ROLLBACK",flush=True)
