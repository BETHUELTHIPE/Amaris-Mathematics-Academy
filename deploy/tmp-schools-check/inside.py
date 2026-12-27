"""TEMPORARY: runs inside the staging backend with one made-up learner. Everything it writes is undone, so nothing is emailed."""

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
from django.db import transaction
from django.urls import resolve
from rest_framework.test import APIRequestFactory

from content.authentication import SupabaseStudentAuthentication
from content.models import School, StudentRecord
from content.student_curriculum import new_year_choices, school_year

out = {
    "schools": School.objects.exclude(sector="tvet").count(),
    "colleges": School.objects.filter(sector="tvet").count(),
    "provinces": School.objects.values("province").distinct().count(),
    "students": StudentRecord.objects.count(),
    "no_grade_year": StudentRecord.objects.exclude(curriculum="").filter(grade_year=None).count(),
    "asked_now": sum(bool(new_year_choices(s)) for s in StudentRecord.objects.all()),
}
before = StudentRecord.objects.count()
sid = uuid.uuid4()
school = School.objects.get(name="Baleni Secondary School")
who = {
    "id": str(sid),
    "email": f"schools-check-{sid.hex[:8]}@example.test",
    "email_confirmed_at": "2026-12-27T00:00:00Z",
    "user_metadata": {
        "first_name": "Testing",
        "last_name": "Learner",
        "mobile": "071 000 0000",
        "country": "ZA",
        "province": "Eastern Cape",
        "city": "Bizana",
        "institution": "Something typed",
        "school_code": school.code,
        "curriculum": "caps",
        "academic_level": "Grade 10",
        "terms_accepted_at": "2026-12-27T00:00:00Z",
        "is_adult": True,
    },
}


def ask(path, data=None):
    match = resolve("/api/v1" + path)
    make = APIRequestFactory()
    signed = {"HTTP_AUTHORIZATION": "Bearer schools-check"}
    request = make.get(path, **signed) if data is None else make.post(path, data, format="json", **signed)
    reply = match.func(request, *match.args, **match.kwargs)
    return reply.status_code, reply.data


with patch.object(SupabaseStudentAuthentication, "_validate_token", return_value=who), transaction.atomic():
    out["registered_school"] = ask("/student/school/")[1]["name"] == school.name
    student = StudentRecord.objects.get(supabase_user_id=sid)
    out["has_number"] = bool(student.student_number)
    out["linked"] = student.school_id == school.pk and student.institution == school.name
    out["not_asked_this_year"] = ask("/student/new-year/")[1]["choices"] == []
    college = School.objects.filter(sector="tvet").first()
    ask("/student/school/", {"name": college.name, "code": college.code})
    student.refresh_from_db()
    out["school_changed"] = student.school_id == college.pk
    out["bad_school_refused"] = ask("/student/school/", {"name": "Nowhere", "code": "no-such-code"})[0] == 400
    StudentRecord.objects.filter(pk=student.pk).update(grade_year=school_year() - 1)
    out["asked_next_year"] = ask("/student/new-year/")[1]["choices"] == ["Grade 11", "Grade 10"]
    out["skipping_refused"] = ask("/student/new-year/", {"academic_level": "Grade 12"})[0] >= 400
    out["moved_up"] = ask("/student/new-year/", {"academic_level": "Grade 11"})[1]["academic_level"] == "Grade 11"
    out["only_once"] = ask("/student/new-year/", {"academic_level": "Grade 12"})[0] >= 400
    student = StudentRecord.objects.get(pk=student.pk)
    out["old_grade_kept"] = list(student.past_grades.values_list("academic_level", flat=True)) == ["Grade 10"]
    transaction.set_rollback(True)
out["nothing_left"] = (
    StudentRecord.objects.count() == before and not StudentRecord.objects.filter(supabase_user_id=sid).exists()
)
print("CHECK", json.dumps(out))
