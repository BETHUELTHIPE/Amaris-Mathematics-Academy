"""TEMPORARY: runs inside the staging backend. Test records only, all named RDSMOVE; mail goes to aliases of the site's own mailbox."""
import json, os, sys, uuid
from datetime import timedelta
from pathlib import Path

if Path("/proc/1").exists() and "--local" not in sys.argv:
    rows = []
    for p in Path("/proc").iterdir():
        if not p.name.isdecimal() or int(p.name) == os.getpid():
            continue
        try:
            if b"gunicorn" in (p / "cmdline").read_bytes():
                rows.append((int(p.name), p, dict(x.split(b"=", 1) for x in (p / "environ").read_bytes().split(b"\0") if b"=" in x)))
        except OSError:
            continue
    _, proc, env = min(rows, key=lambda r: r[0])
    os.environb.clear(); os.environb.update(env); os.chdir(os.readlink(proc / "cwd"))
sys.path.insert(0, os.getcwd())
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "amaris_cms.settings")
import django
django.setup()
from django.conf import settings
from django.contrib.auth import get_user_model
from django.utils import timezone
from rest_framework.test import APIRequestFactory, force_authenticate
from content.authentication import SupabaseStudentPrincipal
from content.library_models import LibraryResource
from content.live_class_views import LiveClassBookingStatusView, LiveClassCheckoutView, LiveClassInvoiceDownloadView, LiveClassSlotView
from content.models import Course, LiveClassBooking, Payment, StudentRecord, TutorAvailabilitySlot, VideoRequest
from content.student_views import CheckoutView
from content.video_request_views import VideoRequestCheckoutView
from student_support.views import StudentSupportView

NotificationOutbox = django.apps.apps.get_model("content", "NotificationOutbox")
assert os.environ.get("PAYFAST_MODE", "").lower() in ("test", "sandbox") or "--local" in sys.argv
mode, run = sys.argv[1], sys.argv[2]
box = settings.EMAIL_HOST_USER if "@" in (settings.EMAIL_HOST_USER or "") else "qa@example.test"
name, domain = box.split("@")
alias = lambda who: f"{name.split('+')[0]}+rdsmove{who}{run}@{domain}"
sid = uuid.uuid5(uuid.NAMESPACE_URL, f"rdsmove-{run}")
key = lambda k: f"rdsmove{k}{run}"
factory = APIRequestFactory()


def call(view, method="get", data=None, fmt="json", **kw):
    student = StudentRecord.objects.get(supabase_user_id=sid)
    req = getattr(factory, method)("/", data, format=fmt) if method != "get" else factory.get("/", data)
    force_authenticate(req, user=SupabaseStudentPrincipal(student, str(sid), student.email))
    res = view.as_view()(req, **kw)
    if res.status_code >= 400:
        raise SystemExit(f"FAILED {view.__name__} {res.status_code} {str(getattr(res, 'data', ''))[:300]}")
    return res


out = {}
if mode == "setup":
    StudentRecord.objects.get_or_create(supabase_user_id=sid, defaults=dict(email=alias("student"), first_name="Testing", last_name="Prsixtwofive", curriculum="caps", academic_level="Grade 12"))
    tutor, _ = get_user_model().objects.get_or_create(username=f"rdsmove-tutor-{run}", defaults=dict(email=alias("tutor"), first_name="Testing", last_name="Tutor", is_active=False))
    start = (timezone.now() + timedelta(days=300)).replace(minute=0, second=0, microsecond=0)
    slot, _ = TutorAvailabilitySlot.objects.get_or_create(tutor=tutor, starts_at=start, defaults=dict(ends_at=start + timedelta(hours=1), programme="caps", subject="mathematics", level="Grade 12", zoom_join_url="https://zoom.us/j/0000000000", is_active=True))
    out["slot_listed"] = str(slot.pk) in json.dumps(LiveClassSlotView.as_view()(factory.get("/")).data, default=str)
    a = call(LiveClassCheckoutView, "post", dict(slot_id=slot.pk, topic="RDS move staging test", idempotency_key=key("lc"))).data
    out["forms"] = {"live class": (a["gateway_url"], a["fields"])}
    course = Course.objects.filter(status=Course.Status.PUBLISHED, is_published=True, price__gt=0).order_by("price")
    for c in course:
        try:
            b = call(CheckoutView, "post", dict(course_slug=c.slug, idempotency_key=key("co"))).data
        except SystemExit as exc:
            out["course_note"] = str(exc)
            continue
        out["forms"]["course"] = (b["gateway_url"], b["fields"])
        break
    v = call(VideoRequestCheckoutView, "post", dict(programme="caps", subject="mathematics", level="Grade 12", topic="RDS move staging test", request_type=VideoRequest.RequestType.values[0], preferred_duration_minutes=15, idempotency_key=key("vr")), fmt="multipart").data
    out["forms"]["video request"] = (v["gateway_url"], v["fields"])
elif mode == "status":
    b = LiveClassBooking.objects.get(idempotency_key=key("lc"))
    out["live class"] = dict(status=b.status, invoice=bool(b.invoice_number), student_mail=bool(b.confirmation_sent_at), tutor_mail=bool(b.tutor_confirmation_sent_at), admin_mail=bool(b.admin_confirmation_sent_at))
    p = Payment.objects.filter(student__supabase_user_id=sid).first()
    if p:
        out["course"] = dict(status=p.status, enrolled=bool(p.enrollment_id), mail=list(NotificationOutbox.objects.filter(payment=p).values_list("status", flat=True)))
    v = VideoRequest.objects.get(idempotency_key=key("vr"))
    out["video request"] = dict(status=v.status, **{f.name: bool(getattr(v, f.name)) for f in v._meta.fields if f.name.endswith("_sent_at")})
elif mode == "mail":
    # Staging has no scheduler, so hand the worker the email jobs once, and only if every waiting message is a test one.
    from django.db.models import Q
    from amaris_cms.celery import app
    boxes = NotificationOutbox.objects.filter(status="queued")
    classes = LiveClassBooking.objects.filter(status="confirmed").filter(Q(confirmation_sent_at=None) | Q(tutor_confirmation_sent_at=None) | Q(admin_confirmation_sent_at=None))
    videos = VideoRequest.objects.filter(Q(status="queued", confirmation_sent_at=None) | Q(status="queued", position_one_sent_at=None) | Q(status="recording", recording_sent_at=None) | Q(status="ready", ready_notification_sent_at=None))
    real = dict(course=boxes.exclude(destination__contains="+rdsmove").count(), classes=classes.exclude(student__email__contains="+rdsmove").count(), videos=videos.exclude(student__email__contains="+rdsmove").count())
    out["waiting"] = dict(course=boxes.count(), classes=classes.count(), videos=videos.count())
    out["not_test"] = real
    if not real["course"]:
        for _ in range(boxes.count()):
            app.send_task("content.tasks.deliver_transactional_email", queue="notifications")
    if not real["classes"]:
        app.send_task("content.tasks.deliver_live_class_confirmation", queue="notifications")
    if not real["videos"]:
        app.send_task("content.tasks.deliver_video_request_notifications", queue="notifications")
elif mode == "features":
    ref = LiveClassBooking.objects.get(idempotency_key=key("lc")).reference
    out["booking_page"] = call(LiveClassBookingStatusView, reference=ref).data["status"]
    res = call(LiveClassInvoiceDownloadView, reference=ref)
    body = b"".join(res.streaming_content) if getattr(res, "streaming", False) else res.content
    out["invoice_pdf"] = body[:4] == b"%PDF"
    gen = call(StudentSupportView).data["generation"]
    rid = str(uuid.uuid4())
    turn = call(StudentSupportView, "post", dict(action="send", generation=gen, request_id=rid, kind="complaint", message="RDS move test: my lesson video will not play")).data["turn"]
    out["support_reply"] = bool(turn["reply"])
    out["support_feedback"] = call(StudentSupportView, "post", dict(action="feedback", generation=gen, request_id=rid, outcome="satisfied")).data["turn"]["outcome"]
    out["library_count"] = LibraryResource.objects.count()
elif mode == "finish":
    out["slots_closed"] = TutorAvailabilitySlot.objects.filter(tutor__username=f"rdsmove-tutor-{run}").update(is_active=False)
    out["student_closed"] = StudentRecord.objects.filter(supabase_user_id=sid).update(is_active=False)
    # Test video requests must not hold a place in the tutors' queue.
    out["videos_cancelled"] = VideoRequest.objects.filter(student__email__contains="+rdsmove", topic="RDS move staging test", status__in=["queued", "pending_payment"]).update(status="cancelled")
print("ACCEPT " + json.dumps(out, default=str))
