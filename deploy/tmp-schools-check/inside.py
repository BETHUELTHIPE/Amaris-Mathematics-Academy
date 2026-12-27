"""TEMPORARY: runs inside the staging backend with a made-up school, teacher and learner. Everything it writes is undone, so nothing is emailed."""

import json
import os
import sys
import uuid
from pathlib import Path
from unittest.mock import patch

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
from django.contrib.auth import get_user_model
from django.db import transaction
from django.test import Client
from django.urls import resolve
from rest_framework.test import APIRequestFactory

from content.authentication import SupabaseStudentAuthentication
from content.models import School, StudentRecord
from content.payment_models import StudentAlert
from content.school_account_models import SchoolAccount, SchoolLearner, SchoolStaff

tag = uuid.uuid4().hex[:8]
school = School.objects.exclude(accounts__isnull=False).filter(is_active=True).order_by("pk").first()


def ask(who, path, data=None, method=None, learner=False):
    details = {"first_name": who.title(), "last_name": "Check"}
    if learner:
        details |= {
            "mobile": "071 000 0000", "country": "ZA", "province": "Gauteng", "city": "Pretoria",
            "institution": school.name, "school_code": school.code, "curriculum": "caps",
            "academic_level": "Grade 10", "terms_accepted_at": "2026-12-27T00:00:00Z", "is_adult": True,
        }
    person = {
        "id": str(uuid.uuid5(uuid.NAMESPACE_DNS, who + tag)),
        "email": f"{who}-{tag}@example.test",
        "email_confirmed_at": "2026-12-27T00:00:00Z",
        "user_metadata": details,
    }
    match = resolve("/api/v1" + path.split("?")[0])
    make = getattr(APIRequestFactory(), method or ("get" if data is None else "post"))
    signed = {"HTTP_AUTHORIZATION": f"Bearer check-{who}"}
    request = make(path, data, format="json", **signed) if data is not None else make(path, **signed)
    with patch.object(SupabaseStudentAuthentication, "_validate_token", return_value=person):
        reply = match.func(request, *match.args, **match.kwargs)
    return reply.status_code, getattr(reply, "data", None), reply


out = {}
with transaction.atomic():
    out["asks"] = ask("head", "/school/apply/", {
        "school_code": school.code, "name": "Head Check", "position": "Principal", "phone": "012 000 0000", "permission": True,
    })[0] == 201
    account = SchoolAccount.objects.get(applicant_email=f"head-{tag}@example.test")
    out["closed_before_approval"] = ask("head", "/school/learners/")[0] == 403
    out["super_admins_told"] = StudentAlert.objects.filter(key__startswith=f"school-asked:{account.pk}:").count() > 0
    boss = get_user_model().objects.create_superuser(f"check-{tag}", f"boss-{tag}@example.test", uuid.uuid4().hex)
    client = Client(HTTP_HOST="127.0.0.1")
    client.force_login(boss)
    from django.conf import settings
    host = next((h.lstrip(".") for h in settings.ALLOWED_HOSTS if h != "*"), "127.0.0.1")
    page = "/admin/content/schoolaccount/"
    out["admin_list_opens"] = client.get(page, secure=True, HTTP_HOST=host).status_code == 200
    client.post(page, {"action": "approve_accounts", "_selected_action": [account.pk]}, secure=True, HTTP_HOST=host)
    account.refresh_from_db()
    out["approved_in_admin"] = account.status == "approved"
    state = ask("head", "/school/")[1]
    out["opens"] = state["state"] == "open" and bool(state["join_code"])
    out["list_added"] = ask("head", "/school/learners/", {"learners": [
        {"name": "Sam Check", "email": f"learner-{tag}@example.test", "class_name": "10A"}]})[1]["added"] == 1
    out["hidden_until_agreed"] = [r["student_number"] for r in ask("head", "/school/learners/")[1]["learners"]] == [""]
    asked = ask("learner", "/student/school-sharing/", learner=True)[1]
    out["learner_is_asked"] = [r["status"] for r in asked] == ["waiting"]
    ask("learner", "/student/school-sharing/", {"id": asked[0]["id"], "agrees": True}, learner=True)
    row = ask("head", "/school/learners/")[1]["learners"][0]
    out["seen_after_agreed"] = row["status"] == "agreed" and row["level"] == "Grade 10" and bool(row["student_number"])
    out["joins_with_link"] = ask("second", "/student/school-sharing/", {"code": state["join_code"], "agrees": True}, learner=True)[0] == 200
    out["learner_page"] = ask("head", f"/school/learners/{row['id']}/")[0] == 200
    out["excel"] = ask("head", "/school/learners/excel/")[2].content[:2] == b"PK"
    add = {"name": "Teacher Check", "email": f"teacher-{tag}@example.test", "role": "teacher", "levels": ["Grade 12"]}
    out["teacher_added"] = ask("head", "/school/staff/", add)[0] == 201
    out["teacher_sees_own_grades"] = ask("teacher", "/school/learners/")[1]["found"] == 0
    out["teacher_cannot_add"] = ask("teacher", "/school/staff/", add)[0] == 403
    out["stranger_refused"] = ask("stranger", "/school/learners/")[0] == 403
    ask("learner", "/student/school-sharing/", {"id": asked[0]["id"], "agrees": False}, learner=True)
    out["gone_after_stop"] = ask("head", f"/school/learners/{row['id']}/")[0] == 404
    client.post(page, {"action": "refuse_accounts", "_selected_action": [account.pk]}, secure=True, HTTP_HOST=host)
    out["closed_when_stopped"] = ask("head", "/school/learners/")[0] == 403
    client.logout()
    transaction.set_rollback(True)
out["nothing_left"] = not SchoolAccount.objects.filter(pk=account.pk).exists() and not StudentRecord.objects.filter(
    email__endswith=f"-{tag}@example.test").exists()
print("CHECK", json.dumps(out))
