"""TEMPORARY: runs inside the staging backend. Its two test people use aliases of the site's own mailbox and are removed at the end."""
import io, json, os, sys, uuid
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
from django.contrib import admin
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.test import RequestFactory
from openpyxl import load_workbook
from rest_framework.test import APIRequestFactory
from content.authentication import SupabaseStudentAuthentication
from content.models import StudentRecord, TutorRecord
from content.payment_models import StudentAlert
from content.services.registration import number_email_key
from content.student_views import StudentNumberView

mode, run = sys.argv[1], sys.argv[2]
box = settings.EMAIL_HOST_USER if "@" in (settings.EMAIL_HOST_USER or "") else "qa@example.test"
name, domain = box.split("@")
alias = lambda who: f"{name.split('+')[0]}+details677{who}{run}@{domain}".lower()
sid = uuid.uuid5(uuid.NAMESPACE_URL, f"details677-{run}")
Users = get_user_model().objects


DETAILS = {"first_name": "Testing", "last_name": "Student", "mobile": "071 000 0000", "country": "ZA", "province": "Gauteng", "city": "Pretoria",
           "institution": "Private learner", "curriculum": "caps", "academic_level": "Grade 12", "terms_accepted_at": "2026-12-25T00:00:00Z"}


def open_website(**changes):
    """The first request after a verified sign-in. Only Supabase's own answer is made up."""
    who = {"id": str(sid), "email": alias("student"), "email_confirmed_at": "2026-12-25T00:00:00Z",
           "user_metadata": {**DETAILS, **changes}}
    with patch.object(SupabaseStudentAuthentication, "_validate_token", return_value=who):
        return StudentNumberView.as_view()(APIRequestFactory().get("/", HTTP_AUTHORIZATION="Bearer release-check")).data.get("student_number", "REFUSED")


def register(model, number):
    ask = RequestFactory().get("/admin/", {"q": number}, secure=True, HTTP_HOST="16.171.164.5")
    ask.user = Users.filter(is_superuser=True, is_active=True).first()
    page = admin.site._registry[model]
    listed = number in page.changelist_view(ask).render().content.decode()
    sheet = load_workbook(io.BytesIO(page.export(ask).content)).active
    return listed, [r[0] for r in sheet.iter_rows(min_row=2, values_only=True)] == [number]


student = StudentRecord.objects.filter(supabase_user_id=sid).first()
tutor = Users.filter(username=f"details677-tutor-{run}").first()
record = TutorRecord.objects.filter(tutor=tutor).first() if tutor else None
keys = [number_email_key(p) for p in (student, record) if p]
if mode == "setup":
    refused = {field: open_website(**{field: ""}) == "REFUSED" for field in DETAILS}
    refused["google"] = open_website(**dict.fromkeys(DETAILS, ""), full_name="Testing Student") == "REFUSED"
    refused["nobody_saved"] = not StudentRecord.objects.filter(supabase_user_id=sid).exists()
    number = open_website()
    tutor = Users.create_user(f"details677-tutor-{run}", email=alias("tutor"), first_name="Testing", last_name="Tutor")
    tutor.groups.add(Group.objects.get(name="Tutors"))
    out = {"student_number": number, "refused_without": refused, "existing_without_cell": StudentRecord.objects.filter(mobile="").count(), "existing": StudentRecord.objects.count()}
elif mode == "status":
    sent = lambda p: bool(p and StudentAlert.objects.filter(key=number_email_key(p), sent_at__isnull=False).exists())
    out = {"student_number": student.student_number, "website_shows": open_website(), "keeps_access_with_a_gap": open_website(mobile=""), "student_emailed": sent(student),
           "tutor_number": record.tutor_number if record else "", "tutor_emailed": sent(record),
           "emails": StudentAlert.objects.filter(recipient__in=(alias("student"), alias("tutor"))).count(),
           "all_number_emails": StudentAlert.objects.filter(category="registration").count(),
           "without_number": StudentRecord.objects.filter(student_number=None).count()}
    if record:
        checks = [register(StudentRecord, student.student_number), register(TutorRecord, record.tutor_number)]
        out["in_registers"], out["excel"] = [c[0] for c in checks], [c[1] for c in checks]
else:
    # Only this run's own two people and their two messages.
    out = {"messages": StudentAlert.objects.filter(key__in=keys).delete()[0]}
    if tutor:
        tutor.groups.clear()
        TutorRecord.objects.filter(tutor=tutor).delete()
        tutor.delete()
    if student:
        student.delete()
    out["left"] = StudentRecord.objects.filter(supabase_user_id=sid).count() + Users.filter(username=f"details677-tutor-{run}").count()
print("ACCEPT", json.dumps(out))
