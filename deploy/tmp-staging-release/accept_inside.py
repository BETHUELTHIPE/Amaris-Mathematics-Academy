"""TEMPORARY: runs inside the staging backend. Its made-up learner and parent use aliases of the site's own mailbox and are removed at the end."""
import json, os, sys, urllib.request, uuid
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
from datetime import date, timedelta
from django.conf import settings
from django.contrib.auth import get_user_model
from django.test import Client, RequestFactory
from django.contrib import admin
from content.authentication import SupabaseStudentAuthentication
from content.models import StudentRecord
from content.parent_report_models import ParentContact, ProgressReport, StudentActivity
from content.payment_models import StudentAlert
from content.services.progress_reports import ready_to_send, report_figures
from content.services.registration import number_email_key

mode, run = sys.argv[1], sys.argv[2]
box = settings.EMAIL_HOST_USER if "@" in (settings.EMAIL_HOST_USER or "") else "qa@example.test"
name, domain = box.split("@")
alias = lambda who: f"{name.split('+')[0]}+parent679{who}{run}@{domain}".lower()
sid = uuid.uuid5(uuid.NAMESPACE_URL, f"parent679-{run}")
FIRST_DAY = date(2026, 12, 14)  # Before any real report, so it can never be mistaken for one.
WEB = "http://127.0.0.1:8080"
HEAD = {"Host": "16.171.164.5", "X-Forwarded-Proto": "https"}
DETAILS = {"first_name": "Testing", "last_name": "Learner", "mobile": "071 000 0000", "country": "ZA", "province": "Gauteng", "city": "Pretoria",
           "institution": "Private learner", "curriculum": "caps", "academic_level": "Grade 10", "terms_accepted_at": "2026-12-25T00:00:00Z",
           "is_adult": False, "parent_name": "Testing Parent", "parent_email": alias("parent")}


def open_website(**changes):
    """A signed-in request through the whole backend. Only Supabase's own answer is made up."""
    who = {"id": str(sid), "email": alias("student"), "email_confirmed_at": "2026-12-25T00:00:00Z", "user_metadata": {**DETAILS, **changes}}
    with patch.object(SupabaseStudentAuthentication, "_validate_token", return_value=who):
        r = Client(HTTP_HOST="16.171.164.5").get("/api/v1/student/number/", secure=True, HTTP_AUTHORIZATION="Bearer release-check")
    return r.status_code == 200 and bool(r.json().get("student_number"))


def page(says):
    with urllib.request.urlopen(urllib.request.Request(f"{WEB}/parent-reports/{parent.token}", headers=HEAD), timeout=15) as r:
        return says in r.read().decode()


def answer(agrees):
    ask = urllib.request.Request(f"{WEB}/api/v1/parent-reports/{parent.token}/", data=json.dumps({"agrees": agrees}).encode(), method="POST",
                                 headers={**HEAD, "Content-Type": "application/json"})
    with urllib.request.urlopen(ask, timeout=15) as r:
        return json.loads(r.read())["status"]


student = StudentRecord.objects.filter(supabase_user_id=sid).first()
parent = ParentContact.objects.filter(student=student).first() if student else None
links = StudentAlert.objects.filter(key__startswith=f"parent-link:{parent.token}:") if parent else StudentAlert.objects.none()
if mode == "setup":
    out = {"refused_without_age": not open_website(is_adult=None), "refused_without_parent": not open_website(parent_email=""),
           "refused_own_address": not open_website(parent_email=alias("student"))}
    out["nobody_saved"] = not StudentRecord.objects.filter(supabase_user_id=sid).exists()
    out["registered"] = open_website()
    out["parent_saved"] = ParentContact.objects.filter(student__supabase_user_id=sid, email=alias("parent"), status="waiting").exists()
    out["visit_noted"] = StudentActivity.objects.filter(student__supabase_user_id=sid, kind="visit").exists()
elif mode == "status":
    report = ProgressReport.objects.filter(student=student).first()
    out = {"asked_and_sent": links.filter(sent_at__isnull=False).exists(), "link_emails": links.count(), "status": parent.status,
           "page_waiting": parent.status != "waiting" or page("Yes, send me the reports"),
           "reports": ProgressReport.objects.filter(student=student).count(), "report_sent": bool(report and report.emailed_at),
           "to_the_parent": bool(report and report.emailed_to == alias("parent")), "error": report.last_error if report else ""}
elif mode == "agree":
    out = {"agreed": answer(True) == "confirmed", "page_says_so": page("Stop the reports")}
    parent.refresh_from_db()
    # The next real report is only due on 11 January, so this made-up learner gets one for the last two weeks now.
    report = ProgressReport.objects.create(student=student, period_start=FIRST_DAY, figures=report_figures(student, FIRST_DAY))
    out["waiting_to_go"] = ready_to_send().filter(pk=report.pk).exists()
    ask = RequestFactory().get("/admin/", secure=True, HTTP_HOST="16.171.164.5")
    ask.user = get_user_model().objects.filter(is_superuser=True, is_active=True).first()
    out["admin_pdf"] = admin.site._registry[ProgressReport].pdf_view(ask, report.pk).content.startswith(b"%PDF")
elif mode == "stop":
    out = {"stopped": answer(False) == "stopped", "page_says_so": page("You do not get progress reports")}
    late = ProgressReport.objects.create(student=student, period_start=FIRST_DAY - timedelta(days=14), figures=report_figures(student, FIRST_DAY - timedelta(days=14)))
    out["nothing_more_goes"] = not ready_to_send().filter(pk=late.pk).exists()
    late.delete()
else:
    # Only this run's own learner, their parent, report and messages.
    gone = links.delete()[0]
    if student:
        gone += StudentAlert.objects.filter(key=number_email_key(student)).delete()[0]
        student.delete()
    out = {"messages": gone, "left": StudentRecord.objects.filter(supabase_user_id=sid).count() + StudentAlert.objects.filter(recipient__in=(alias("student"), alias("parent"))).count(),
           "real_parents_waiting": ParentContact.objects.count()}
print("ACCEPT", json.dumps(out))
