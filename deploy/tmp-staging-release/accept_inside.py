"""TEMPORARY: runs inside the staging backend. Its made-up student uses an alias of the site's own mailbox and is removed at the end."""
import json, os, sys, urllib.error, urllib.request, uuid
from pathlib import Path
from unittest.mock import patch

if "--local" not in sys.argv:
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
from django.contrib import admin
from django.test import Client, RequestFactory
from content.authentication import SupabaseStudentAuthentication
from content.live_students import live_student, live_students
from content.models import StudentRecord
from content.payment_models import StudentAlert
from content.student_page_models import StudentPageView

mode, run = sys.argv[1], sys.argv[2]
box = settings.EMAIL_HOST_USER if "@" in (settings.EMAIL_HOST_USER or "") else "qa@example.test"
name, domain = box.split("@")
email = f"{name.split('+')[0]}+live680{run}@{domain}".lower()
sid = uuid.uuid5(uuid.NAMESPACE_URL, f"live680-{run}")
WEB = "http://127.0.0.1:8080"
HEAD = {"Host": "16.171.164.5", "X-Forwarded-Proto": "https"}
DETAILS = {"first_name": "Testing", "last_name": f"Live{run}", "mobile": "071 000 0000", "country": "ZA", "province": "Gauteng", "city": "Pretoria",
           "institution": "Private learner", "curriculum": "caps", "academic_level": "Grade 10", "terms_accepted_at": "2026-12-25T00:00:00Z", "is_adult": True}


def tell(path):
    """A signed-in request through the whole backend. Only Supabase's own answer is made up."""
    who = {"id": str(sid), "email": email, "email_confirmed_at": "2026-12-25T00:00:00Z", "user_metadata": DETAILS}
    with patch.object(SupabaseStudentAuthentication, "_validate_token", return_value=who):
        return Client(HTTP_HOST="16.171.164.5").post("/api/v1/student/presence/", {"path": path}, content_type="application/json", secure=True,
                                                     HTTP_AUTHORIZATION="Bearer release-check").status_code


def refused(url, body=None, **head):
    try:
        urllib.request.urlopen(urllib.request.Request(WEB + url, data=body, headers={**HEAD, **head}, method="POST"), timeout=10)
    except urllib.error.HTTPError as err:
        return err.code
    return 200


student = StudentRecord.objects.filter(supabase_user_id=sid).first()
if mode == "follow":
    out = {"page_saved": tell("/dashboard/library") == 204, "next_page_saved": tell("/courses") == 204, "query_refused": tell("/dashboard?x=1") == 400}
    student = StudentRecord.objects.get(supabase_user_id=sid)
    row = live_students(f"Live{run}", "online")["students"][0]
    out["listed_now"] = row["now"]["text"] == "Looking at the courses"
    out["details"] = bool(row["number"]) and row["email"] == email and bool(row["mobile"]) and row["grade"] == "Grade 10"
    out["history"] = [e["text"] for e in live_student(student)["events"]][:2] == ["Looking at the courses", "In the Library"]
    boss = get_user_model().objects.filter(is_superuser=True, is_active=True).first()
    ask = RequestFactory().get("/admin/", secure=True, HTTP_HOST="16.171.164.5")
    ask.user = boss
    out["page_opens"] = f"Live{run}" in admin.site.live_student(ask, student.pk).render().content.decode()
    out["visitor_refused_by_website"] = refused("/api/student-presence", b'{"path":"/"}', **{"Content-Type": "application/json", "Origin": "https://16.171.164.5"}) == 401
    out["other_site_refused"] = refused("/api/student-presence", b'{"path":"/"}', **{"Content-Type": "application/json", "Origin": "https://elsewhere.example.test"}) == 403
else:
    # Only this run's own student and their messages.
    gone = StudentAlert.objects.filter(recipient=email).delete()[0]
    if student:
        student.delete()
    out = {"messages": gone, "left": StudentRecord.objects.filter(supabase_user_id=sid).count() + StudentPageView.objects.filter(student__supabase_user_id=sid).count()}
print("ACCEPT", json.dumps(out))
