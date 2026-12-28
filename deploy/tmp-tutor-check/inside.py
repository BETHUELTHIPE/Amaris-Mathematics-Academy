"""TEMPORARY: runs inside the staging backend. Prints counts and yes/no only, never a name or address."""

import hashlib
import json
import os
import sys
from pathlib import Path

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


from collections import Counter

from django.contrib.auth import get_user_model

from content.models import StudentRecord, TutorRecord, TutorTeachingScope
from content.payment_models import StudentAlert
from content.school_account_models import SchoolAccount, SchoolLearner, SchoolStaff, SchoolTutor
from content.services import school_tutors
from content.services.registration import approved_tutors

SALT, WANTED = "62189f21e4689ed11e80c0373f9a1960", "81dbbfd597efd83ce87acadfd2b99030b5bbf5aa6b70bcd17f3a1055bab52074d367878fea05c2bffa2d3001cf00d5ed36a569b5d8c11531916fa2c7e2d6a8ff"


def is_it(text):
    text = (text or "").strip().lower()
    if not text.endswith("@gmail.com") or len(text) != 26:
        return False
    return hashlib.scrypt(text.encode(), salt=bytes.fromhex(SALT), n=2**14, r=8, p=1).hex() == WANTED


out = {"users": [], "learners": [], "schools": [], "school_staff": []}
User = get_user_model()
for u in User.objects.all():
    by_name, by_email = is_it(u.username), is_it(u.email)
    if by_name or by_email:
        out["users"].append(dict(by_name=by_name, by_email=by_email, has_email=bool(u.email), active=u.is_active,
            staff=u.is_staff, root=u.is_superuser, named=bool(u.get_full_name().strip()),
            groups=list(u.groups.values_list("name", flat=True)), signed_in=bool(u.last_login),
            joined=u.date_joined.isoformat()[:16], number=TutorRecord.objects.filter(tutor=u).exists(),
            scopes=TutorTeachingScope.objects.filter(tutor=u, active=True).count()))
for s in StudentRecord.objects.all():
    if is_it(s.email):
        out["learners"].append(dict(teacher=s.is_teacher, active=s.is_active, made=s.created_at.isoformat()[:16]))
for a in SchoolAccount.objects.all():
    g = school_tutors.grades_of([a.pk]).get(a.pk, {})
    out["schools"].append(dict(pk=str(a.pk), status=a.status, grades={f"{c} {l}": n for (c, l), n in g.items()},
        places=SchoolTutor.objects.filter(account=a).count(), managers=a.staff.filter(role="manager").count(),
        changed=str(a.tutors_changed_at)[:16], emailed=str(a.tutors_emailed_at)[:16]))
    out["schools"][-1]["emails"] = [dict(sent=str(x.sent_at)[:16], tries=x.attempts)
        for x in StudentAlert.objects.filter(key__startswith=f"school-tutors:{a.pk}:")]
    out["schools"][-1]["tutor_grades"] = [[p.curriculum, p.level, is_it(p.tutor.email)] for p in a.tutors.select_related("tutor")]
    out["schools"][-1].update(asked=a.created_at.isoformat()[:16], decided=str(a.decided_at)[:16], learners=[
        dict(status=x.status, level=x.academic_level, curriculum=x.curriculum, made=x.created_at.isoformat()[:16], number=bool(x.student_number), has_account=bool(x.student_id), emailed=str(x.invited_at)[:16], tries=x.invite_tries, opened=str(x.opened_at)[:16], same_as_tutor=is_it(x.email)) for x in a.learners.all()[:20]])
for m in SchoolStaff.objects.all():
    if is_it(m.email):
        out["school_staff"].append(dict(role=m.role, account=str(m.account_id)))
from datetime import timedelta
from django.contrib.admin.models import LogEntry
from django.utils import timezone
from content.models import School
out["list"] = School.objects.count()
out["tutors"] = approved_tutors().count()
from content.school_account_views import learner_rows, visible_learners
from content.services.school_accounts import links_for
out["school_sees"] = []
for m in SchoolStaff.objects.filter(role="manager").select_related("account"):
    for row in learner_rows(visible_learners(m).filter(account=m.account)):
        row = dict(row)
        out["school_sees"].append({k: row.get(k) for k in ("status", "level", "curriculum", "class_name", "mark", "attended", "missed", "progress", "last_seen", "invite")}
            | {"has_number": bool(row.get("student_number")), "agreed": str(row.get("agreed_at"))[:16]})
for l in SchoolLearner.objects.all():
    out.setdefault("links", []).append(dict(status=l.status, agreed=str(l.agreed_at)[:16], linked=bool(l.student_id)))
for s_ in StudentRecord.objects.all():
    if is_it(s_.email):
        out["learner_grade"] = [s_.curriculum, s_.academic_level, str(s_.last_login_at)[:16] if hasattr(s_, "last_login_at") else ""]
        out["is_asked"] = links_for(s_).count()
print("CHECK " + json.dumps(out, default=str))
