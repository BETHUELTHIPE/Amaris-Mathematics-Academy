"""Reuse the verified staging Gunicorn configuration inside an ECS test command."""

import os
from pathlib import Path


def inherit_staging_gunicorn():
    candidates = []
    for entry in Path("/proc").iterdir():
        if not entry.name.isdecimal() or int(entry.name) == os.getpid():
            continue
        try:
            parts = (entry / "cmdline").read_bytes().split(b"\0")
            if not any(b"/gunicorn" in part or b"gunicorn: " in part for part in parts[:4]):
                continue
            values = dict(item.split(b"=", 1) for item in (entry / "environ").read_bytes().split(b"\0") if b"=" in item)
            candidates.append((int(entry.name), entry, values))
        except OSError:
            continue
    if not candidates:
        raise RuntimeError("No staging Gunicorn environment was readable")
    _, process, values = min(candidates)
    os.environb.clear()
    os.environb.update(values)
    os.chdir(os.readlink(process / "cwd"))
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "amaris_cms.settings")

    from django.conf import settings

    config = settings.DATABASES["default"]
    project = "atyhhjwwxgzeurnwayay"
    host = config.get("HOST", "")
    user = config.get("USER", "")
    if config.get("ENGINE") != "django.db.backends.postgresql" or not (
        host == f"db.{project}.supabase.co"
        or (host.endswith(".pooler.supabase.com") and user.endswith("." + project))
    ):
        raise RuntimeError("The staging worker did not resolve the expected Supabase PostgreSQL project")
