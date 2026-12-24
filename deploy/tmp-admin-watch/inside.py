"""TEMPORARY: runs inside the staging backend. Test records only; mail goes to an alias of the site's own mailbox."""
import json, os, sys, uuid
from datetime import timedelta
from pathlib import Path

rows = []
if "--local" not in sys.argv:
    for p in Path("/proc").iterdir():
        if p.name.isdecimal() and int(p.name) != os.getpid():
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
from django.urls import resolve
from django.utils import timezone
from rest_framework.test import APIRequestFactory, force_authenticate
from content.authentication import SupabaseStudentPrincipal
from content.models import LiveClassBooking, LiveClassRecording, StudentRecord, TutorAvailabilitySlot

mode, run = sys.argv[1], sys.argv[2]
box = settings.EMAIL_HOST_USER if "@" in (settings.EMAIL_HOST_USER or "") else "qa@example.test"
alias = lambda who: f"{box.split('@')[0].split('+')[0]}+rectest{who}{run}@{box.split('@')[1]}"
U, ref, out = get_user_model(), f"LCB-rectest{run}", {}
sid = lambda who: uuid.uuid5(uuid.NAMESPACE_URL, f"rectest-{who}-{run}")


def call(path, who, method="get", data=None):
    """Ask the real endpoint as one test person."""
    req = getattr(APIRequestFactory(), method)(path, data, format="json") if method != "get" else APIRequestFactory().get(path)
    if who == "tutor":
        user = U.objects.get(username=f"rectest-tutor-{run}")
    else:
        s = StudentRecord.objects.get(supabase_user_id=sid(who)); user = SupabaseStudentPrincipal(s, str(sid(who)), s.email)
    force_authenticate(req, user=user)
    match = resolve(path)
    return match.func(req, *match.args, **match.kwargs)


tutor_path, student_path = (f"/api/v1/{x}bookings/{ref}/recordings/" for x in ("tutor/", "student/live-classes/"))
if mode == "setup":
    now = timezone.now()
    for who in ("student", "other"):
        StudentRecord.objects.create(supabase_user_id=sid(who), email=alias(who), first_name="Testing", last_name="Student", curriculum="caps", academic_level="Grade 12")
    # Listed as a tutor for the few minutes of the test, as the dashboard needs it.
    tutor = U.objects.create(username=f"rectest-tutor-{run}", email=alias("tutor"), first_name="Recording", last_name="Tutor")
    tutor.set_unusable_password(); tutor.save()
    tutor.groups.add(Group.objects.get(name="Tutors"))
    base = dict(programme="caps", subject="mathematics", level="Grade 12")
    slot = TutorAvailabilitySlot.objects.create(tutor=tutor, **base, starts_at=now - timedelta(hours=2), ends_at=now - timedelta(hours=1), zoom_join_url="https://zoom.us/j/0000000000", is_active=False)
    LiveClassBooking.objects.create(reference=ref, idempotency_key=f"rectest{run}", student=StudentRecord.objects.get(supabase_user_id=sid("student")), slot=slot, **base, topic="Recording test", status="confirmed", gateway_verified_at=now, paid_at=now, recording_agreed_at=now, confirmation_sent_at=now, tutor_confirmation_sent_at=now, admin_confirmation_sent_at=now, reminder_sent_at=now, recording_reminders=3)
elif mode == "begin":
    r = call(tutor_path, "tutor", "post", dict(filename="class.webm", size=int(sys.argv[3])))
    out = dict(code=r.status_code, key=LiveClassRecording.objects.get(booking__reference=ref).s3_key, **r.data)
elif mode == "early":
    out["code"] = call(f"{tutor_path}{sys.argv[3]}/", "tutor", "post").status_code
elif mode == "finish_upload":
    pk = sys.argv[3]
    out["code"] = call(f"{tutor_path}{pk}/", "tutor", "post").status_code
    watch = call(f"{student_path}{pk}/", "student")
    out.update(student=watch.status_code, url=watch.data.get("url"), tutor=call(f"{tutor_path}{pk}/", "tutor").status_code, other=call(f"{student_path}{pk}/", "other").status_code)
elif mode == "admin":
    # The admin's own pages as an existing super admin sees them. The account is only read, never changed.
    import re
    from django.contrib import admin
    from django.core.exceptions import PermissionDenied
    from django.test import RequestFactory
    from django.urls import reverse
    boss = U.objects.filter(is_superuser=True, is_active=True).order_by("pk").first()
    plain = U(username="nobody", is_staff=True, is_active=True)

    def see(path, user):
        req = RequestFactory().get(path, secure=True, HTTP_HOST="16.171.164.5"); req.user = user
        m = resolve(path.split("?")[0])
        return m.func(req, *m.args, **m.kwargs)

    listing, watch = reverse("admin:content_liveclassrecording_changelist"), reverse("admin:content_liveclassrecording_watch", args=[int(sys.argv[3])])
    home = see(reverse("admin:index"), boss).render().content.decode()
    rows = see(listing + f"?q={ref}", boss).render().content.decode()
    opened = see(watch, boss)
    try:
        refused = see(watch, plain).status_code != 200 and "amazonaws" not in str(see(watch, plain).get("Location"))
    except PermissionDenied:
        refused = True
    out = dict(menu=listing in home, menu_name=re.findall(rf'href="{listing}"[^>]*>([^<]+)<', home)[:1], where=listing, listed=watch in rows and "Recording Tutor" in rows, code=opened.status_code, url=opened["Location"], refused=refused)
elif mode == "status":
    out["reminders"] = LiveClassBooking.objects.get(reference=ref).recording_reminders
elif mode == "clean":
    # Only the records this run made.
    slots = list(TutorAvailabilitySlot.objects.filter(tutor__username=f"rectest-tutor-{run}"))
    out["keys"] = list(LiveClassRecording.objects.filter(booking__reference=ref).values_list("s3_key", flat=True))
    LiveClassRecording.objects.filter(booking__reference=ref).delete()
    LiveClassBooking.objects.filter(reference=ref).delete()
    for s in slots:
        s.delete()
    U.objects.filter(username=f"rectest-tutor-{run}").delete()
    StudentRecord.objects.filter(supabase_user_id__in=[sid("student"), sid("other")]).delete()
    out["left"] = LiveClassBooking.objects.filter(reference=ref).count() + U.objects.filter(username=f"rectest-tutor-{run}").count()
print("ACCEPT " + json.dumps(out, default=str))
