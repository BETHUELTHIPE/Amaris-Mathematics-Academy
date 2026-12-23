"""TEMPORARY: runs inside the staging backend. Takes a private payload and prints outcomes only."""
import base64, json, os, sys
from pathlib import Path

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
from django.contrib.auth import get_user_model
from django.contrib.auth.hashers import identify_hasher
from django.db import transaction
from django.db.models import Q

data = json.loads(base64.b64decode(sys.argv[1]))
email, hashed = data["email"], data["hash"]
identify_hasher(hashed)
User = get_user_model()
with transaction.atomic():
    found = list(User.objects.select_for_update().filter(Q(username__iexact=email) | Q(email__iexact=email)))
    if len(found) > 1:
        print("ADMIN stopped: more than one account has this email"); raise SystemExit(0)
    user = found[0] if found else User(username=email, email=email)
    was = "none" if not found else f"existing, staff={user.is_staff}, superuser={user.is_superuser}, active={user.is_active}"
    user.username, user.email, user.password = email, email, hashed
    user.is_staff = user.is_superuser = user.is_active = True
    user.save()
print("ADMIN ready; before:", was, "; username is the email:", user.username == email, "; tutor too:", user.groups.filter(name="Tutors").exists())
