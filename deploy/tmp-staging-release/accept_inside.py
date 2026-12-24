"""TEMPORARY: runs inside the staging backend. Test records only; mail goes to aliases of the site's own mailbox."""
import json, os, sys, uuid
from datetime import timedelta
from pathlib import Path

rows = []
if "--local" not in sys.argv:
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
from django.contrib.auth.models import Group
from django.utils import timezone
from rest_framework.test import APIRequestFactory, force_authenticate
from content.authentication import SupabaseStudentPrincipal
from content.live_class_request_views import LiveClassRequestView, TutorBookingAnswerView
from content.live_class_views import LiveClassBookingStatusView, LiveClassCheckoutResumeView
from content.models import LiveClassBooking, StudentRecord, TutorAvailabilitySlot
from content.tutor_views import TutorDashboardView

assert os.environ.get("PAYFAST_MODE", "").lower() in ("test", "sandbox") or "--local" in sys.argv
mode, run = sys.argv[1], sys.argv[2]
from content.models import BookingAdminEmail
from django.core.files.storage import storages
box = settings.EMAIL_HOST_USER if "@" in (settings.EMAIL_HOST_USER or "") else "qa@example.test"
name, domain = box.split("@")
alias = lambda who: f"{name.split('+')[0]}+booktest{who}{run}@{domain}"
sid = lambda who: uuid.uuid5(uuid.NAMESPACE_URL, f"booktest-{who}-{run}")
key = lambda k: f"booktest{k}{run}"
names = {"busy": "Busytest", "free": "Freetest"}
factory = APIRequestFactory()
U = get_user_model()
T = lambda who: U.objects.get(username=f"booktest-{who}-{run}")


def call(view, who, method="get", data=None, tutor=False, **kw):
    req = getattr(factory, method)("/", data, format="json") if method != "get" else factory.get("/")
    if tutor:
        user = T(who)
    else:
        s = StudentRecord.objects.get(supabase_user_id=sid(who)); user = SupabaseStudentPrincipal(s, str(sid(who)), s.email)
    force_authenticate(req, user=user)
    res = view.as_view()(req, **kw)
    if res.status_code >= 400 and res.status_code != 409:
        raise SystemExit(f"FAILED {view.__name__} {res.status_code} {str(getattr(res, 'data', ''))[:300]}")
    return res


def book(who, k, start, tutor, hours=1):
    return call(LiveClassRequestView, who, "post", dict(tutor_id=T(tutor).pk, programme="caps", subject="mathematics", level="Grade 12", topic="Booking test", starts_at=start.isoformat(), duration_hours=hours, idempotency_key=key(k)))


# A Sunday at 02:00 South African time, far from any real class.
day = timezone.localtime() + timedelta(days=200)
night = (day + timedelta(days=(6 - day.weekday()) % 7)).replace(hour=2, minute=0, second=0, microsecond=0)
ref = lambda k: LiveClassBooking.objects.get(idempotency_key=key(k)).reference
sast = lambda m: timezone.localtime(m).strftime("%a %H:%M")
out = {}
if mode == "admins":
    # The two owner addresses differ only in their ending, so neither is written here.
    main = U.objects.get(email__iendswith="30@gmail.com", is_active=True, is_superuser=True)
    second = main.email.lower().replace("30@", "8@")
    rows = list(U.objects.filter(email__iexact=second))
    out["second_account"] = [dict(staff=u.is_staff, superuser=u.is_superuser, active=u.is_active, password=u.has_usable_password(), groups=[g.name for g in u.groups.all()], login_is_email=u.username.lower() == second) for u in rows]
    if len(rows) <= 1:
        u = rows[0] if rows else U(username=second, email=second)
        if not rows:
            u.set_unusable_password()
        u.is_staff = u.is_superuser = u.is_active = True
        u.save()
        out["second_now"] = dict(superuser=u.is_superuser, password=u.has_usable_password(), created=not rows)
    others = [a for a in U.objects.filter(is_active=True, is_superuser=True).exclude(email="").values_list("email", flat=True) if a.lower() not in (main.email.lower(), second)]
    out["student_records_of_second"] = StudentRecord.objects.filter(email__iexact=second).count()
    out["other_super_admins"] = ["ends " + a[a.index("@") - 2:a.index("@")] for a in others]
    out["ready"] = len(rows) <= 1 and not others
elif mode == "setup":
    out["real_tutors"] = U.objects.filter(is_active=True, groups__name="Tutors").distinct().count()
    for who in ("one", "two"):
        StudentRecord.objects.get_or_create(supabase_user_id=sid(who), defaults=dict(email=alias(who), first_name="Testing", last_name="Student", curriculum="caps", academic_level="Grade 12"))
    for who, first in names.items():
        t, _ = U.objects.get_or_create(username=f"booktest-{who}-{run}", defaults=dict(email=alias(who), first_name=first, last_name="Tutor", is_active=True))
        t.groups.add(Group.objects.get(name="Tutors"))
    out["listed"] = sum(r["name"].startswith(tuple(names.values())) for r in call(LiveClassRequestView, "one").data)
    a = book("one", "a", night, "busy"); out["first"] = (a.status_code, a.data.get("status"), sast(night))
    b = book("two", "b", night, "busy")
    out["second_same_time"] = (b.status_code, b.data.get("detail"), [sast(m) for m in b.data.get("suggested_times", [])], "other tutor offered" if any(x["id"] == T("free").pk for x in b.data["free_tutors"]) else [x["id"] for x in b.data["free_tutors"]].__len__())
    c = book("two", "c", b.data["suggested_times"][0], "busy"); out["second_offered_time"] = (c.status_code, c.data.get("status"))
    d = book("two", "d", night, "free"); out["second_other_tutor"] = (d.status_code, d.data.get("status"))
    dash = json.dumps(call(TutorDashboardView, "busy", tutor=True).data, default=str)
    out["tutor_sees_both"] = ref("a") in dash and ref("c") in dash
elif mode == "answer":
    out["accept"] = call(TutorBookingAnswerView, "busy", "post", dict(accept=True, zoom_join_url="https://zoom.us/j/0000000000"), tutor=True, reference=ref("a")).data["status"]
    out["decline"] = call(TutorBookingAnswerView, "busy", "post", dict(accept=False, reason="I am travelling that night."), tutor=True, reference=ref("c")).data["status"]
    seen = call(LiveClassBookingStatusView, "two", reference=ref("c")).data
    out["student_sees_reason"] = seen["decline_reason"]
    p = call(LiveClassCheckoutResumeView, "one", "post", {}, reference=ref("a")).data
    out["forms"] = {"accepted class": (p["gateway_url"], p["fields"])}
    LiveClassBooking.objects.filter(idempotency_key=key("d"), status="requested").update(hold_expires_at=timezone.now())
elif mode == "status":
    for k in "acd":
        b = LiveClassBooking.objects.get(idempotency_key=key(k))
        out[k] = dict(status=b.status, tutor_told=bool(b.request_sent_at), student_told=bool(b.answer_sent_at), confirmed_mails=[bool(b.confirmation_sent_at), bool(b.tutor_confirmation_sent_at), bool(b.admin_confirmation_sent_at)], invoice=bool(b.invoice_number))
    store = storages["booking_emails"]
    for e in BookingAdminEmail.objects.filter(booking__idempotency_key__in=[key(k) for k in "acd"]).order_by("pk"):
        row = dict(sent=bool(e.sent_at), to=len(e.recipients.split(", ")) if e.recipients else 0, s3=bool(e.s3_saved_at), error=e.last_error)
        if e.event == "declined":
            row["has_reason"] = "I am travelling that night." in e.body
        if e.s3_saved_at:
            try:
                row["encrypted"] = store.connection.meta.client.head_object(Bucket=store.bucket_name, Key=e.s3_key).get("ServerSideEncryption")
            except Exception as exc:
                row["encrypted"] = type(exc).__name__
        out.setdefault("super_admin_emails", {})[f"{e.booking.idempotency_key[8]} {e.event}"] = row
elif mode == "finish":
    mine = LiveClassBooking.objects.filter(student__supabase_user_id__in=[sid("one"), sid("two")])
    out["bookings_ended"] = mine.exclude(status="declined").update(status="cancelled")
    out["slots_closed"] = TutorAvailabilitySlot.objects.filter(tutor__username__in=[f"booktest-{w}-{run}" for w in names]).update(is_active=False)
    out["students_closed"] = StudentRecord.objects.filter(supabase_user_id__in=[sid("one"), sid("two")]).update(is_active=False)
    out["tutors_closed"] = U.objects.filter(username__in=[f"booktest-{w}-{run}" for w in names]).update(is_active=False)
print("ACCEPT " + json.dumps(out, default=str))
