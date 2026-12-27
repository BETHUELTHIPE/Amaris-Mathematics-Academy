"""TEMPORARY: runs inside the staging backend to check teacher accounts. MODE check undoes all it writes; open and clean make and remove one made-up teacher."""

import json
import os
import sys
import uuid
from pathlib import Path
from unittest.mock import patch

MODE, TAG, PASSWORD = os.environ["CHECK"].split(":")
if "--local" not in sys.argv:
    rows = []
    for p in Path("/proc").iterdir():
        if not p.name.isdecimal() or int(p.name) == os.getpid():
            continue
        try:
            if b"gunicorn" in (p / "cmdline").read_bytes():
                pairs = (p / "environ").read_bytes().split(b"\0")
                rows.append((int(p.name), p, dict(x.split(b"=", 1) for x in pairs if b"=" in x)))
        except OSError:
            continue
    _, proc, env = min(rows, key=lambda r: r[0])
    os.environb.clear()
    os.environb.update(env)
    os.chdir(os.readlink(proc / "cwd"))
sys.path.insert(0, os.getcwd())
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "amaris_cms.settings")
import django

django.setup()

from urllib.request import Request, urlopen

from django.conf import settings
from django.db import transaction
from django.urls import resolve
from rest_framework.test import APIRequestFactory

from content.authentication import SupabaseStudentAuthentication
from content.models import StudentRecord
from content.payment_models import StudentAlert
from content.teaching import teacher_note

TEACHER = f"teacher-{TAG}@example.test"
DETAILS = {
    "account_type": "teacher", "first_name": "Thandi", "last_name": "Check", "mobile": "071 000 0000",
    "country": "ZA", "province": "Gauteng", "city": "Pretoria", "institution": "Check High School", "is_adult": True,
    "parent_name": "", "parent_email": "", "terms_accepted_at": "2026-12-27T00:00:00Z",
    "curriculum": "caps", "academic_level": "Grade 10",
    "teaching_grades": ["caps:Grade 10", "ncv:NCV Level 3"], "teaching_subjects": ["Mathematics", "Accounting"],
}
out = {}


def supabase(method, path, body=None):
    key = settings.SUPABASE_SECRET_KEY
    headers = {"apikey": key, "Authorization": f"Bearer {key}", "Content-Type": "application/json"}
    request = Request(settings.SUPABASE_URL.rstrip("/") + "/auth/v1/admin/users" + path, headers=headers, method=method,
                      data=json.dumps(body).encode() if body else None)
    with urlopen(request, timeout=20) as reply:
        return json.loads(reply.read() or b"{}")


def sign_ins():
    return [u for u in supabase("GET", "?per_page=50")["users"] if u.get("email") == TEACHER]


def ask(path, data=None):
    person = {"id": str(uuid.uuid5(uuid.NAMESPACE_DNS, TAG)), "email": TEACHER,
              "email_confirmed_at": "2026-12-27T00:00:00Z", "user_metadata": DETAILS}
    match = resolve("/api/v1" + path)
    signed = {"HTTP_AUTHORIZATION": "Bearer check"}
    make = APIRequestFactory()
    request = make.get(path, **signed) if data is None else make.post(path, data, format="json", **signed)
    with patch.object(SupabaseStudentAuthentication, "_validate_token", return_value=person):
        return match.func(request, *match.args, **match.kwargs)


if MODE == "check":
    out["learners_are_still_learners"] = StudentRecord.objects.filter(is_teacher=False).exists()
    with transaction.atomic():
        me = ask("/student/number/").data
        out["teacher_number"] = me["student_number"].startswith("TCH-2026-")
        out["school_grades_subjects"] = me["teaching"] == {
            "school": "Check High School", "grades": DETAILS["teaching_grades"], "subjects": DETAILS["teaching_subjects"]}
        out["number_is_emailed"] = StudentAlert.objects.filter(recipient=TEACHER).count() == 1
        wanted = {"curriculum": "ncv", "academic_level": "NCV Level 3"}
        out["changes_class"] = ask("/student/curriculum/", wanted).status_code == 200 and ask("/student/curriculum/").data == wanted
        saved = ask("/student/teaching/", {"grades": ["ieb:Grade 12"], "subjects": ["Mathematics"]})
        out["changes_what_they_teach"] = saved.status_code == 200 and ask("/student/curriculum/").data["curriculum"] == "ieb"
        out["tutor_reads_it"] = teacher_note(StudentRecord.objects.get(email=TEACHER)).endswith("Teaches Mathematics for IEB Grade 12.")
        transaction.set_rollback(True)
elif MODE == "open":
    # The record is made here and not by the first visit, so that no email goes to a made-up address.
    user = supabase("POST", "", {"email": TEACHER, "password": PASSWORD, "email_confirm": True, "user_metadata": DETAILS})
    StudentRecord.objects.create(supabase_user_id=user["id"], email=TEACHER, first_name="Thandi", last_name="Check",
        mobile="071 000 0000", institution="Check High School", is_teacher=True, is_adult=True, curriculum="caps",
        academic_level="Grade 10", teaching_grades="CAPS Grade 10, NC(V) Level 3", teaching_subjects="Mathematics, Accounting")
    out["opened"] = True
else:
    out["class_changed_in_browser"] = StudentRecord.objects.filter(email=TEACHER, curriculum="ncv").exists()
    for user in sign_ins():
        supabase("DELETE", f"/{user['id']}")
    StudentRecord.objects.filter(email=TEACHER).delete()
if MODE != "open":
    out["nothing_left"] = not sign_ins() and not StudentRecord.objects.filter(email=TEACHER).exists() \
        and not StudentAlert.objects.filter(recipient=TEACHER).exists()
print("CHECK", json.dumps(out))
