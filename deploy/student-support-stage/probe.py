import os
import re
from pathlib import Path

# Inherit the isolated candidate's exact running Django configuration without exposing secrets.
candidates = []
for entry in Path("/proc").iterdir():
    if not entry.name.isdecimal() or int(entry.name) == os.getpid():
        continue
    try:
        parts = (entry / "cmdline").read_bytes().split(b"\0")
        if not any(b"/gunicorn" in part or b"gunicorn: " in part for part in parts[:4]):
            continue
        env = dict(s.split(b"=", 1) for s in (entry / "environ").read_bytes().split(b"\0") if b"=" in s)
        candidates.append((int(entry.name), entry, env))
    except (OSError, PermissionError):
        pass
assert candidates
_, proc, env = min(candidates)
os.environb.clear()
os.environb.update(env)
os.chdir(os.readlink(proc / "cwd"))
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "amaris_cms.settings")

import django
from django.conf import settings

cfg = settings.DATABASES["default"]
ref = "atyhhjwwxgzeurnwayay"
assert cfg["ENGINE"] == "django.db.backends.postgresql"
assert cfg["HOST"] == f"db.{ref}.supabase.co" or (
    cfg["HOST"].endswith(".pooler.supabase.com") and cfg["USER"].endswith("." + ref)
)
django.setup()
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import HTTPRedirectHandler, Request, build_opener
from uuid import uuid4

from django.core.management import call_command
from django.db import connection, transaction
from django.db.migrations.executor import MigrationExecutor
from django.test import override_settings
from django.urls import reverse
from rest_framework.test import APIClient

from student_support.models import StudentSupportThread, StudentSupportTurn

targets = [("student_support", "0001_private_history")]
with transaction.atomic():
    with connection.cursor() as cursor:
        cursor.execute("SELECT pg_advisory_xact_lock(%s)", [834917602])
    executor = MigrationExecutor(connection)
    plan = executor.migration_plan(targets)
    assert all(
        not backwards and (migration.app_label, migration.name) in targets
        for migration, backwards in plan
    )
    if plan:
        call_command("migrate", "student_support", interactive=False, verbosity=0)
    assert not MigrationExecutor(connection).migration_plan(targets)
    with connection.cursor() as cursor:
        for model in (StudentSupportThread, StudentSupportTurn):
            table = model._meta.db_table
            cursor.execute("SELECT relrowsecurity FROM pg_class WHERE oid = %s::regclass", [table])
            assert cursor.fetchone() == (True,)
            cursor.execute(
                "SELECT has_table_privilege(rolname, %s, 'SELECT,INSERT,UPDATE,DELETE') "
                "FROM pg_roles WHERE rolname IN ('anon', 'authenticated')",
                [table],
            )
            assert not any(row[0] for row in cursor.fetchall())

class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None

host = "51.20.206.175"
assert host in settings.ALLOWED_HOSTS
client = build_opener(NoRedirect())
for path, allowed in [
    ("/dashboard/complaint-or-suggestion", (200, 302, 303, 307, 308)),
    ("/api/student-support", (401,)),
]:
    try:
        response = client.open(
            Request("http://127.0.0.1:3000" + path, headers={"Host": host, "X-Forwarded-Proto": "https"}),
            timeout=8,
        )
    except HTTPError as error:
        response = error
    assert response.code in allowed, (path, response.code)
    if response.code == 200:
        body = response.read(1024 * 1024).decode(errors="replace")
        assert re.search(r"(?:NEXT_REDIRECT|http-equiv=.refresh.).{0,150}/login", body, re.IGNORECASE)
    elif response.code != 401:
        assert "/login" in response.headers["Location"]
    else:
        assert "no-store" in response.headers["Cache-Control"]

def account(suffix):
    uid = uuid4()
    return {"id": str(uid), "email": f"support-{suffix}-{uid}@example.test", "email_confirmed_at": "confirmed"}

profiles = {k: account(k) for k in ("owner", "other")}
url = reverse("student-support")
cache = {**settings.CACHES, "default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache",
                                        "LOCATION": str(uuid4())}}
with (
    override_settings(CACHES=cache),
    transaction.atomic(),
    patch("content.authentication.SupabaseStudentAuthentication._validate_token", profiles.__getitem__),
    patch("student_support.policies.request_assistant_response", side_effect=RuntimeError("synthetic offline check")),
):
    owner = APIClient()
    assert owner.get(url, secure=True, HTTP_HOST=host).status_code == 401
    owner.credentials(HTTP_AUTHORIZATION="Bearer owner")
    history = owner.get(url, secure=True, HTTP_HOST=host)
    assert history.status_code == 200 and history["Cache-Control"] == "private, no-store"
    generation = history.json()["generation"]

    def send(action, **values):
        return owner.post(url, {"action": action, "generation": generation, **values},
                          format="json", secure=True, HTTP_HOST=host)

    key = str(uuid4())
    response = send("send", kind="complaint", request_id=key, message="Could you help with my class cancellation?")
    assert response.status_code == 200
    assert "Payment Policy" in response.json()["turn"]["reply"]
    response = send("feedback", request_id=key, outcome="satisfied")
    assert response.status_code == 200 and response.json()["turn"]["outcome"] == "satisfied"
    response = send("send", kind="suggestion", request_id=str(uuid4()), message="Could you add a timetable?")
    assert response.status_code == 200 and response.json()["turn"]["closing"].startswith("Thank you")
    other = APIClient()
    other.credentials(HTTP_AUTHORIZATION="Bearer other")
    response = other.get(url, secure=True, HTTP_HOST=host)
    assert response.status_code == 200 and response.json()["turns"] == []
    assert len(owner.get(url, secure=True, HTTP_HOST=host).json()["turns"]) == 2
    clear = send("clear")
    assert clear.status_code == 200 and clear.json()["turns"] == []
    transaction.set_rollback(True)
from content.models import StudentRecord
assert not StudentRecord.objects.filter(email__in=[p["email"] for p in profiles.values()]).exists()
print("STUDENT_SUPPORT_PRIVATE_STAGING_GATE_PASSED; MIGRATION_VERIFIED; SYNTHETIC_RECORDS_ROLLED_BACK")
