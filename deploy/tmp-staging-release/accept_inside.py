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
from content.live_class_request_views import LiveClassRequestView, TutorBookingAnswerView, TutorBookingZoomLinkView
from content.live_class_views import LiveClassBookingStatusView, LiveClassCheckoutResumeView, StudentUpcomingClassesView
from content.models import LiveClassBooking, StudentRecord, TutorAvailabilitySlot
from content.tutor_views import TutorDashboardView

assert os.environ.get("PAYFAST_MODE", "").lower() in ("test", "sandbox") or "--local" in sys.argv
mode, run = sys.argv[1], sys.argv[2]
box = settings.EMAIL_HOST_USER if "@" in (settings.EMAIL_HOST_USER or "") else "qa@example.test"
name, domain = box.split("@")
alias = lambda who: f"{name.split('+')[0]}+booktest{who}{run}@{domain}"
sid = lambda who: uuid.uuid5(uuid.NAMESPACE_URL, f"booktest-{who}-{run}")
key = lambda k: f"booktest{k}{run}"
names = {"busy": "Busytest", "free": "Freetest"}
factory = APIRequestFactory()
U = get_user_model()
T = lambda who: U.objects.get(username=f"booktest-{who}-{run}")


def call(view, who, method="get", data=None, tutor=False, refused=False, **kw):
    req = getattr(factory, method)("/", data, format="json") if method != "get" else factory.get("/")
    if tutor:
        user = T(who)
    else:
        s = StudentRecord.objects.get(supabase_user_id=sid(who)); user = SupabaseStudentPrincipal(s, str(sid(who)), s.email)
    force_authenticate(req, user=user)
    res = view.as_view()(req, **kw)
    if refused:
        return res.status_code
    if res.status_code >= 400 and res.status_code != 409:
        raise SystemExit(f"FAILED {view.__name__} {res.status_code} {str(getattr(res, 'data', ''))[:300]}")
    return res


def book(who, k, start, tutor, hours=1):
    return call(LiveClassRequestView, who, "post", dict(tutor_id=T(tutor).pk, programme="caps", subject="mathematics", level="Grade 12", topic="Booking test", starts_at=start.isoformat(), duration_hours=hours, idempotency_key=key(k), recording_agreed=True))


# A Sunday at 02:00 South African time, far from any real class.
day = timezone.localtime() + timedelta(days=200)
night = (day + timedelta(days=(6 - day.weekday()) % 7)).replace(hour=2, minute=0, second=0, microsecond=0)
ref = lambda k: LiveClassBooking.objects.get(idempotency_key=key(k)).reference
sast = lambda m: timezone.localtime(m).strftime("%a %H:%M")
out = {}
first, second = "https://us05web.zoom.us/j/11111111111?pwd=stagingtest", "https://us05web.zoom.us/j/22222222222?pwd=stagingtest"
link = lambda who: [r["zoom_join_url"] for r in call(StudentUpcomingClassesView, who).data]
if mode == "setup":
    from content.services.zoom_links import zoom_link_problem
    real = LiveClassBooking.objects.filter(status__in=("confirmed", "pending_payment"), slot__ends_at__gt=timezone.now()).select_related("slot")
    out["upcoming_classes_with_a_wrong_link"] = [timezone.localtime(b.slot.starts_at).strftime("%d %b %H:%M") for b in real if zoom_link_problem(b.slot.zoom_join_url)]
    for who in ("one", "two"):
        StudentRecord.objects.get_or_create(supabase_user_id=sid(who), defaults=dict(email=alias(who), first_name="Testing", last_name="Student", curriculum="caps", academic_level="Grade 12"))
    t, _ = U.objects.get_or_create(username=f"booktest-busy-{run}", defaults=dict(email=alias("busy"), first_name="Busytest", last_name="Tutor", is_active=True))
    t.groups.add(Group.objects.get(name="Tutors"))
    out["booked"] = book("one", "a", night, "busy").status_code
    answer = lambda url: call(TutorBookingAnswerView, "busy", "post", dict(accept=True, zoom_join_url=url), tutor=True, refused=True, reference=ref("a"))
    out["wrong_links_refused"] = [answer(u) for u in ("https://meet.example.com/abc", "https://zoom.us/j/123", "https://zoom.us/s/11111111111")]
    out["accepted"] = answer(first)
    out["before_payment"] = link("one")
    p = call(LiveClassCheckoutResumeView, "one", "post", {}, reference=ref("a")).data
    out["forms"] = {"accepted class": (p["gateway_url"], p["fields"])}
elif mode == "change":
    out["tutor_changes_link"] = call(TutorBookingZoomLinkView, "busy", "patch", dict(zoom_join_url=second), tutor=True, reference=ref("a")).status_code
elif mode == "status":
    b = LiveClassBooking.objects.select_related("slot").get(idempotency_key=key("a"))
    which = lambda u: {first: "first", second: "second", "": "none"}.get(u, "other")
    out.update(status=b.status, confirmed_mails=[bool(b.confirmation_sent_at), bool(b.tutor_confirmation_sent_at), bool(b.admin_confirmation_sent_at)],
               link_emailed=which(b.zoom_link_sent), link_on_dashboard=[which(u) for u in link("one")],
               link_on_booking_page=which(call(LiveClassBookingStatusView, "one", reference=b.reference).data["zoom_join_url"]), other_student_sees=link("two"))
elif mode == "finish":
    mine = LiveClassBooking.objects.filter(student__supabase_user_id__in=[sid("one"), sid("two")])
    out["bookings_ended"] = mine.update(status="cancelled")
    out["slots_closed"] = TutorAvailabilitySlot.objects.filter(tutor__username=f"booktest-busy-{run}").update(is_active=False)
    out["students_closed"] = StudentRecord.objects.filter(supabase_user_id__in=[sid("one"), sid("two")]).update(is_active=False)
    out["tutors_closed"] = U.objects.filter(username=f"booktest-busy-{run}").update(is_active=False)
print("ACCEPT " + json.dumps(out, default=str))
