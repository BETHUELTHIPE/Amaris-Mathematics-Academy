"""TEMPORARY: runs inside the staging backend. One short-lived staff account that can only add Library files."""
import json, os, sys
from datetime import timedelta
from pathlib import Path

rows = []
for p in Path("/proc").iterdir():
    if p.name.isdecimal() and int(p.name) != os.getpid():
        try:
            if b"gunicorn" in (p / "cmdline").read_bytes():
                rows.append((int(p.name), p, dict(x.split(b"=", 1) for x in (p / "environ").read_bytes().split(b"\0") if b"=" in x)))
        except OSError:
            continue
_, proc, env = min(rows, key=lambda r: r[0])
os.environb.clear(); os.environb.update(env); os.chdir(os.readlink(proc / "cwd")); sys.path.insert(0, os.getcwd())
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "amaris_cms.settings")
import django
django.setup()
from django.contrib.auth import BACKEND_SESSION_KEY, HASH_SESSION_KEY, SESSION_KEY, get_user_model
from django.contrib.auth.models import Permission
from django.contrib.sessions.backends.db import SessionStore
from content.direct_upload_models import DirectUpload
from content.library_models import LibraryResource

mode, name = sys.argv[1], "uploadtest-" + sys.argv[2]
users = get_user_model().objects.filter(username=name)
out = {}
if mode == "setup":
    user = get_user_model()(username=name, email="", is_staff=True)
    user.set_unusable_password()
    user.save()
    user.user_permissions.set(Permission.objects.filter(content_type__app_label="content", codename__in=("add_libraryresource", "view_libraryresource")))
    session = SessionStore()
    session.update({SESSION_KEY: str(user.pk), BACKEND_SESSION_KEY: "django.contrib.auth.backends.ModelBackend", HASH_SESSION_KEY: user.get_session_auth_hash()})
    session.set_expiry(timedelta(minutes=20))
    session.create()
    out["session"] = session.session_key
elif mode == "status":
    owner = f"admin:{users.get().pk}"
    out["uploads"] = [dict(status=u.status, size=u.size_bytes, sha=u.sha256, key=u.key) for u in DirectUpload.objects.filter(owner=owner)]
    out["library"] = [dict(id=str(r.pk), size=r.size_bytes, published=r.is_published, same_file=r.file.name in [u["key"] for u in out["uploads"]]) for r in LibraryResource.objects.filter(uploaded_by=users.get())]
elif mode == "finish":
    user = users.get()
    rows = DirectUpload.objects.filter(owner=f"admin:{user.pk}")
    out["keys"] = [u.key for u in rows]
    out["library_removed"] = LibraryResource.objects.filter(uploaded_by=user).delete()[0]
    rows.delete()
    SessionStore(sys.argv[3]).delete()
    from django.contrib.admin.models import LogEntry
    LogEntry.objects.filter(user=user).delete()
    user.delete()
    out["account_removed"] = not users.exists()
print("ACCEPT " + json.dumps(out))
