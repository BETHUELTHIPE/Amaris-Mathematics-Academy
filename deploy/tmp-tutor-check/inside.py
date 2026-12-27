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
from content.school_account_models import SchoolAccount, SchoolStaff, SchoolTutor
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
            scopes=list(TutorTeachingScope.objects.filter(tutor=u).values_list("curriculum", "level", "active"))))
for s in StudentRecord.objects.all():
    if is_it(s.email):
        out["learners"].append(dict(teacher=s.is_teacher, active=s.is_active, made=s.created_at.isoformat()[:16]))
for a in SchoolAccount.objects.all():
    g = school_tutors.grades_of([a.pk]).get(a.pk, {})
    out["schools"].append(dict(pk=str(a.pk), status=a.status, grades={f"{c} {l}": n for (c, l), n in g.items()},
        places=SchoolTutor.objects.filter(account=a).count(), managers=a.staff.filter(role="manager").count(),
        changed=str(a.tutors_changed_at)[:16], emailed=str(a.tutors_emailed_at)[:16]))
for m in SchoolStaff.objects.all():
    if is_it(m.email):
        out["school_staff"].append(dict(role=m.role, account=str(m.account_id)))
out["tutors"] = approved_tutors().count()
if MODE == "form":
    import uuid
    from django.conf import settings
    from django.contrib.auth.models import Group
    from django.db import transaction
    from django.test import Client

    t = uuid.uuid4().hex[:8]
    host = next((h for h in settings.ALLOWED_HOSTS if h and h[0] not in ".*"), "localhost")
    url = "/admin/content/tutorteachingscope/add/"
    f = {}
    with transaction.atomic():
        boss = User.objects.create_superuser(f"check-{t}", f"check-{t}@example.test", uuid.uuid4().hex)
        new = User.objects.create_user(f"tutor-{t}", f"tutor-{t}@example.test")
        client = Client(raise_request_exception=False, HTTP_HOST=host)
        client.force_login(boss)
        page = client.get(url, secure=True)
        html = page.content.decode()
        f["opens"] = page.status_code == 200
        f["ticks"] = html.count('name="grades"') == 15 and "CAPS Grade 8" in html and "Grade 7" not in html
        f["hint"] = "Only active tutors are listed" in html
        f["others_hidden"] = new.email not in html
        f["refuses_others"] = client.post(url, {"tutor": new.pk, "grades": ["caps:Grade 9"]}, secure=True).status_code == 200
        new.groups.add(Group.objects.get(name="Tutors"))
        f["tutor_listed"] = new.email in client.get(url, secure=True).content.decode()
        saved = client.post(url, {"tutor": new.pk, "grades": ["caps:Grade 9", "ieb:Grade 12"]}, secure=True)
        f["saves_two"] = saved.status_code == 302 and TutorTeachingScope.objects.filter(tutor=new, active=True).count() == 2
        client.session.flush()
        transaction.set_rollback(True)
    f["nothing_left"] = not User.objects.filter(username__endswith=t).exists()
    out["form"] = f
print("CHECK " + json.dumps(out, default=str))
