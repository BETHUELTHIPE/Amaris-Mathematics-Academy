"""TEMPORARY: runs inside the staging backend to check Excel uploads. MODE check undoes all it writes; open and clean make and remove one made-up school."""

import json
import os
import sys
import uuid
from pathlib import Path
from unittest.mock import patch

MODE, TAG, HASH = os.environ["CHECK"].split(":")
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

import io
from datetime import timedelta
from urllib.request import Request, urlopen

from django.conf import settings
from django.core import mail
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import transaction
from django.test import override_settings
from django.urls import resolve
from django.utils import timezone
from openpyxl import load_workbook
from rest_framework.test import APIRequestFactory

from content.authentication import SupabaseStudentAuthentication
from content.models import School, StudentRecord
from content.school_account_models import SchoolAccount, SchoolLearner, SchoolStaff
from content.services import school_uploads

LEARNER = f"learner-{TAG}@example.test"
out = {}


def supabase(method, path):
    key = settings.SUPABASE_SECRET_KEY
    headers = {"apikey": key, "Authorization": f"Bearer {key}"}
    request = Request(settings.SUPABASE_URL.rstrip("/") + "/auth/v1/admin/users" + path, headers=headers, method=method)
    with urlopen(request, timeout=20) as reply:
        return json.loads(reply.read() or b"{}")


def sign_ins():
    """Made-up people of this check, among the newest sign-ins."""
    return [u for u in supabase("GET", "?per_page=50")["users"] if (u.get("email") or "").endswith(f"-{TAG}@example.test")]


def school_and_head():
    school = School.objects.exclude(accounts__isnull=False).filter(is_active=True).order_by("pk").first()
    account = SchoolAccount.objects.create(school=school, applicant_id=uuid.uuid5(uuid.NAMESPACE_DNS, TAG), status="approved",
        applicant_email=f"head-{TAG}@example.test", applicant_name="Head Check", join_code="CHK" + TAG[:5].upper())
    SchoolStaff.objects.create(account=account, supabase_user_id=account.applicant_id, email=account.applicant_email,
                               name="Head Check", role="manager")
    return account


def ask(path, data=None, who="head", **kind):
    person = {"id": str(uuid.uuid5(uuid.NAMESPACE_DNS, TAG if who == "head" else who + TAG)), "email": f"{who}-{TAG}@example.test",
              "email_confirmed_at": "2026-12-27T00:00:00Z", "user_metadata": kind.pop("details", {"first_name": "Head"})}
    match = resolve("/api/v1" + path.split("?")[0])
    signed = {"HTTP_AUTHORIZATION": f"Bearer check-{who}"}
    make = APIRequestFactory()
    request = make.get(path, **signed) if data is None else make.post(path, data, format=kind.get("format", "json"), **signed)
    with patch.object(SupabaseStudentAuthentication, "_validate_token", return_value=person):
        return match.func(request, *match.args, **match.kwargs)


def send(*rows):
    book = load_workbook(io.BytesIO(ask("/school/learners/template/").content))
    for row in rows:
        book["Learners"].append(row)
    file = io.BytesIO()
    book.save(file)
    data = {"file": SimpleUploadedFile("learners.xlsx", file.getvalue()), "permission": True}
    return ask("/school/learners/upload/", data, format="multipart")


if MODE == "check":
    from content.models import TutorTeachingScope
    from content.services.registration import approved_tutors
    scopes = TutorTeachingScope.objects.filter(active=True, tutor__in=approved_tutors())
    out["count_tutors"] = f"{approved_tutors().distinct().count()}"
    out["count_tutors_with_grades"] = f"{scopes.values('tutor').distinct().count()} in {scopes.values('curriculum', 'level').distinct().count()} grades"
    good = [("Sam", "Check", LEARNER, "CAPS", "Grade 10", "10A"), ("Kim", "Check", f"kim-{TAG}@example.test", "NCV", "Level 2", None),
            ("Lee", "Check", f"lee-{TAG}@example.test", "IEB", 12, None)]
    try:
        with transaction.atomic(), override_settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend"):
            mail.outbox = []
            account = school_and_head()
            out["key_is_set"] = ask("/school/").data["uploads"] is True
            wrong = send(*good, ("Ann", "Check", "none", "CAPS", "Grade 5", None))
            out["faults_save_nothing"] = wrong.status_code == 400 and len(wrong.data["problems"]) == 2 and not account.learners.exists()
            out["uploaded"] = send(*good).data == {"learners": 3, "added": 3, "emails": 3}
            rows = ask("/school/learners/").data["learners"]
            out["grades"] = {r["level"] for r in rows} == {"Grade 10", "Grade 12", "NCV Level 2"}
            out["numbers_differ"] = len({r["student_number"] for r in rows if r["student_number"]}) == 3
            with patch.object(school_uploads, "waiting_emails", lambda real=school_uploads.waiting_emails: real().filter(account=account)):
                out["emails_made"] = school_uploads.send_waiting_emails() == 3
            text = next(m.body for m in mail.outbox if m.to == [LEARNER])
            number = account.learners.get(email=LEARNER).student_number
            out["email_has_number"] = number in text
            out["link_is_this_website"] = "https://" in text and f"{settings.PUBLIC_SITE_URL}/welcome/" in text
            token = text.split("/welcome/")[1].split()[0]
            path = f"/student/welcome/{token}/"
            out["page_answers"] = ask(path).data["student_number"] == number
            password = "Aa1!" + uuid.uuid4().hex
            out["sign_in_made"] = ask(path, {"password": password, "terms": True}).status_code == 201
            made = sign_ins()
            out["address_confirmed"] = len(made) == 1 and bool(made[0].get("email_confirmed_at"))
            out["link_works_once"] = ask(path).status_code == 404
            details = made[0]["user_metadata"] | {"mobile": "071 000 0000", "country": "ZA", "province": "Gauteng",
                                                  "city": "Pretoria", "is_adult": True}
            asked = ask("/student/school-sharing/", who="learner", details=details).data
            out["learner_is_asked"] = [r["status"] for r in asked] == ["waiting"]
            out["number_kept"] = StudentRecord.objects.get(email=LEARNER).student_number == number
            from django.contrib.auth import get_user_model
            from django.contrib.auth.models import Group
            from content.payment_models import StudentAlert
            from content.services import school_tutors
            from content.services.registration import update_register
            for n in range(3):
                user = get_user_model().objects.create_user(f"check-{TAG}-{n}", first_name=f"Check{n}", last_name=TAG)
                user.groups.add(Group.objects.get(name="Tutors"))
                TutorTeachingScope.objects.create(tutor=user, curriculum="ieb", level="Grade 12")
            update_register()
            SchoolLearner.objects.bulk_create(SchoolLearner(account=account, email=f"p{n}-{TAG}@example.test",
                curriculum="ieb", academic_level="Grade 12") for n in range(40))
            school_tutors.assign_tutors()
            found = {row["grade"]: row["tutors"] for row in ask("/school/tutors/").data}
            out["41_learners_get_2_tutors"] = len(found["Grade 12 IEB"]) == 2
            letter = StudentAlert.objects.get(key__startswith=f"school-tutors:{account.pk}:")
            out["school_is_emailed"] = letter.recipient == f"head-{TAG}@example.test" and any(TAG in line for line in letter.details)
            transaction.set_rollback(True)
    finally:
        for user in sign_ins():
            supabase("DELETE", f"/{user['id']}")
elif MODE == "open":
    account = school_and_head()
    # Marked as emailed already, so that the real job sends nothing to a made-up address.
    SchoolLearner.objects.create(account=account, email=LEARNER, name="Sam Check", first_name="Sam", last_name="Check",
        curriculum="caps", academic_level="Grade 10", student_number="STU-CHECK", invite_wanted_at=timezone.now(),
        invited_at=timezone.now() - timedelta(days=2), invites_sent=1, invite_hash=HASH)
    out["opened"] = True
else:
    out["learner_opened_account"] = SchoolLearner.objects.filter(email=LEARNER, opened_at__isnull=False).exists()
    for user in sign_ins():
        supabase("DELETE", f"/{user['id']}")
    SchoolAccount.objects.filter(applicant_email=f"head-{TAG}@example.test").delete()
    StudentRecord.objects.filter(email=LEARNER).delete()
if MODE != "open":
    out["nothing_left"] = not sign_ins() and not SchoolAccount.objects.filter(applicant_email__contains=TAG).exists() \
        and not StudentRecord.objects.filter(email__contains=TAG).exists() and not SchoolLearner.objects.filter(email__contains=TAG).exists()
print("CHECK", json.dumps(out))
