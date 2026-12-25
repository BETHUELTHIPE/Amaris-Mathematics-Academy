"""TEMPORARY: runs inside the staging backend. Test records only, all named PayFast test; mail goes to aliases of the site's own mailbox."""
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
from content.live_class_views import LiveClassBookingStatusView, LiveClassCheckoutResumeView, LiveClassCheckoutView, LiveClassInvoiceDownloadView, LiveClassSlotView
from content.models import Course, LiveClassBooking, Payment, StudentRecord, TutorAvailabilitySlot, VideoRequest
from content.payment_models import StudentAlert
from content.student_views import CheckoutView, PaymentStatusView, StudentNotificationsView, StudentOrdersView
from content.video_request_views import VideoRequestCheckoutResumeView, VideoRequestCheckoutView, VideoRequestStatusView

NotificationOutbox = django.apps.apps.get_model("content", "NotificationOutbox")
assert os.environ.get("PAYFAST_MODE", "").lower() in ("test", "sandbox") or "--local" in sys.argv
mode, run = sys.argv[1], sys.argv[2]
box = settings.EMAIL_HOST_USER if "@" in (settings.EMAIL_HOST_USER or "") else "qa@example.test"
name, domain = box.split("@")
alias = lambda who: f"{name.split('+')[0]}+payfast673{who}{run}@{domain}"
sid = uuid.uuid5(uuid.NAMESPACE_URL, f"payfast673-{run}")
key = lambda k: f"payfast673{k}{run}"
factory = APIRequestFactory()


def call(view, method="get", data=None, fmt="json", refused=False, **kw):
    student = StudentRecord.objects.get(supabase_user_id=sid)
    req = getattr(factory, method)("/", data, format=fmt) if method != "get" else factory.get("/", data)
    force_authenticate(req, user=SupabaseStudentPrincipal(student, str(sid), student.email))
    res = view.as_view()(req, **kw)
    if refused:
        return res.status_code
    if res.status_code >= 400:
        raise SystemExit(f"FAILED {view.__name__} {res.status_code} {str(getattr(res, 'data', ''))[:300]}")
    return res


def refs():
    mine = dict(student__supabase_user_id=sid)
    return [r for m in (Payment, LiveClassBooking, VideoRequest) for r in m.objects.filter(**mine).values_list("reference", flat=True)]


out = {}
if mode == "setup":
    StudentRecord.objects.get_or_create(supabase_user_id=sid, defaults=dict(email=alias("student"), first_name="Testing", last_name="Student", curriculum="caps", academic_level="Grade 12"))
    tutor, _ = get_user_model().objects.get_or_create(username=f"payfast673-tutor-{run}", defaults=dict(email=alias("tutor"), first_name="Testing", last_name="Tutor", is_active=False))
    start = (timezone.now() + timedelta(days=300)).replace(minute=0, second=0, microsecond=0)
    slot, _ = TutorAvailabilitySlot.objects.get_or_create(tutor=tutor, starts_at=start, defaults=dict(ends_at=start + timedelta(hours=1), programme="caps", subject="mathematics", level="Grade 12", zoom_join_url="https://zoom.us/j/0000000000", is_active=True))
    out["slot_listed"] = str(slot.pk) in json.dumps(LiveClassSlotView.as_view()(factory.get("/")).data, default=str)
    a = call(LiveClassCheckoutView, "post", dict(slot_id=slot.pk, topic="PayFast staging test", idempotency_key=key("lc"), recording_agreed=True)).data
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
    v = call(VideoRequestCheckoutView, "post", dict(programme="caps", subject="mathematics", level="Grade 12", topic="PayFast staging test", request_type=VideoRequest.RequestType.values[0], preferred_duration_minutes=15, idempotency_key=key("vr")), fmt="multipart").data
    # Pay for the video the way a student does who left and came back to it later.
    v = call(VideoRequestCheckoutResumeView, "post", {}, reference=VideoRequest.objects.get(idempotency_key=key("vr")).reference).data
    out["forms"]["video request"] = (v["gateway_url"], v["fields"])
elif mode == "refund":
    from content.payment_admin import RefundForm
    from content.payment_models import PaymentWebhookEvent
    from content.services.refunds import record_refund
    b = LiveClassBooking.objects.get(idempotency_key=key("lc")); v = VideoRequest.objects.get(idempotency_key=key("vr")); p = Payment.objects.get(student__supabase_user_id=sid)
    def refund(event, amount):
        form = RefundForm({"event": event.pk, "amount": amount, "refunded_on": timezone.localdate(), "closes_order": "on", "note": "Staging test"})
        if not form.is_valid():
            raise SystemExit("FAILED refund " + form.errors.as_json()[:300])
        record_refund(form.save(commit=False))
        return not RefundForm({"event": event.pk, "amount": amount, "refunded_on": timezone.localdate()}).is_valid()
    paid = PaymentWebhookEvent.objects.filter(payment_status="COMPLETE", verified_at__isnull=False)
    out["second_try_refused"] = [refund(paid.get(local_reference=b.reference, last_error_code="already_paid"), b.amount)]
    out["class_after_extra_refund"] = call(LiveClassBookingStatusView, reference=b.reference).data["status"]
    out["second_try_refused"] += [refund(paid.get(local_reference=o.reference, last_error_code=""), o.amount) for o in (b, v, p)]
elif mode == "alerts":
    rows = StudentAlert.objects.filter(student__supabase_user_id=sid)
    b = LiveClassBooking.objects.get(idempotency_key=key("lc")); v = VideoRequest.objects.get(idempotency_key=key("vr")); p = Payment.objects.select_related("enrollment").get(student__supabase_user_id=sid)
    out["alerts"] = sorted([a.title, bool(a.sent_at), a.attempts] for a in rows)
    out["on_website"] = sorted({n["title"] for n in call(StudentNotificationsView).data} & {a.title for a in rows})
    show = lambda d: [d["status"], str(d["refunded_amount"] or "")]
    out["class"] = show(call(LiveClassBookingStatusView, reference=b.reference).data)
    out["video"] = show(call(VideoRequestStatusView, reference=v.reference).data)
    out["course"] = show(call(PaymentStatusView, reference=p.reference).data) + [p.enrollment.status]
    out["orders"] = sorted([o["kind"], o["status_label"], str(o["refunded_amount"])] for o in call(StudentOrdersView).data)
elif mode == "status":
    b = LiveClassBooking.objects.get(idempotency_key=key("lc"))
    out["live class"] = dict(status=b.status, invoice=bool(b.invoice_number), student_mail=bool(b.confirmation_sent_at), tutor_mail=bool(b.tutor_confirmation_sent_at), admin_mail=bool(b.admin_confirmation_sent_at))
    p = Payment.objects.filter(student__supabase_user_id=sid).first()
    if p:
        out["course"] = dict(status=p.status, enrolled=bool(p.enrollment_id), mail=list(NotificationOutbox.objects.filter(payment=p).values_list("status", flat=True)))
    v = VideoRequest.objects.get(idempotency_key=key("vr"))
    out["video request"] = dict(status=v.status, **{f.name: bool(getattr(v, f.name)) for f in v._meta.fields if f.name.endswith("_sent_at")})
elif mode == "after":
    b = LiveClassBooking.objects.get(idempotency_key=key("lc")); v = VideoRequest.objects.get(idempotency_key=key("vr"))
    out["class_page"] = call(LiveClassBookingStatusView, reference=b.reference).data["status"]
    out["video_page"] = call(VideoRequestStatusView, reference=v.reference).data["status"]
    out["pay_again_refused"] = [call(LiveClassCheckoutResumeView, "post", {}, refused=True, reference=b.reference), call(VideoRequestCheckoutResumeView, "post", {}, refused=True, reference=v.reference)]
    from content.payment_models import PaymentWebhookEvent
    p = Payment.objects.filter(student__supabase_user_id=sid).first()
    paid = [b.reference, v.reference] + ([p.reference] if p else [])
    out["notifications"] = sorted(PaymentWebhookEvent.objects.filter(local_reference__in=paid).values_list("payment_status", "state", "last_error_code"))
    res = call(LiveClassInvoiceDownloadView, reference=b.reference)
    body = b"".join(res.streaming_content) if getattr(res, "streaming", False) else res.content
    out["invoice_pdf"] = body[:4] == b"%PDF"
elif mode == "finish":
    out["slots_closed"] = TutorAvailabilitySlot.objects.filter(tutor__username=f"payfast673-tutor-{run}").update(is_active=False)
    out["student_closed"] = StudentRecord.objects.filter(supabase_user_id=sid).update(is_active=False)
    # Test video requests must not hold a place in the tutors' queue.
    out["videos_cancelled"] = VideoRequest.objects.filter(student__email__contains="+payfast673", topic="PayFast staging test", status__in=["queued", "pending_payment", "payment_review"]).update(status="cancelled")
    out["bookings_ended"] = LiveClassBooking.objects.filter(student__supabase_user_id=sid).update(status="cancelled")
print("ACCEPT " + json.dumps(out, default=str))
