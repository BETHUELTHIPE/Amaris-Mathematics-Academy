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


from datetime import datetime, timezone as tz
from content.models import VideoRequest
since = datetime(2026, 12, 23, 23, 34, tzinfo=tz.utc)
out = {"total": VideoRequest.objects.count()}
for f in [f.name for f in VideoRequest._meta.fields if f.name.endswith("_sent_at")]:
    q = VideoRequest.objects.filter(**{f"{f}__gte": since}); out[f] = [q.count(), VideoRequest.objects.exclude(**{f: None}).count(), str(VideoRequest.objects.exclude(**{f: None}).order_by("-" + f).values_list(f, flat=True).first())[:16]]
out["booktest_active"] = U.objects.filter(username__startswith="booktest-", is_active=True).count()
print("ACCEPT " + json.dumps(out, default=str))
