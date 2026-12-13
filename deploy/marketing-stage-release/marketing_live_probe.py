import os
import secrets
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
assert django.get_version() == "5.2.20"
django.setup()
from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.db import connection, transaction
from django.db.migrations.executor import MigrationExecutor
from django.test import Client
from django.urls import reverse
from marketing.models import CampaignBrief

executor = MigrationExecutor(connection)
targets = [("marketing", "0002_private_campaign_permissions")]
plan = executor.migration_plan(targets)
assert all(not backwards and migration.app_label == "marketing" for migration, backwards in plan)
if plan:
    call_command("migrate", "marketing", interactive=False, verbosity=0)
assert not MigrationExecutor(connection).migration_plan(targets)
host = "51.20.206.175"
assert host in settings.ALLOWED_HOSTS
path = reverse("admin:marketing_campaignbrief_changelist")
login = reverse("admin:login")
assert Client().get(path, secure=True, HTTP_HOST=host).status_code == 302

with transaction.atomic():
    users = get_user_model()
    suffix = secrets.token_hex(10)
    pw = secrets.token_urlsafe(30)
    users.objects.create_superuser(username=f"mkt-e2e-{suffix}", password=pw, email=f"mkt-{suffix}@example.test")
    users.objects.create_user(username=f"mkt-staff-{suffix}", password=pw, is_staff=True)
    c = Client(enforce_csrf_checks=True)

    def get(url):
        return c.get(url, secure=True, HTTP_HOST=host)

    def post(url, data):
        return c.post(
            url, data | {"csrfmiddlewaretoken": c.cookies["csrftoken"].value},
            secure=True, HTTP_HOST=host, HTTP_ORIGIN="https://" + host,
        )

    assert get(login).status_code == 200
    assert post(login, {"username": f"mkt-e2e-{suffix}", "password": pw, "next": path}).status_code == 302
    assert get(path).status_code == 200
    add = reverse("admin:marketing_campaignbrief_add")
    assert get(add).status_code == 200
    response = post(add, {
        "title": "Private disposable stage check " + suffix,
        "campaign_date": "2026-12-27",
        "programme": "Synthetic Maths sample",
        "lesson_details": "A brief, fictional lesson for release testing.",
        "lesson_schedule": "Test time",
        "price_or_offer": "No offer",
        "registration_url": "https://example.test/register",
        "audience": "parents",
        "grade": "Grade 12",
        "short_sms_pitch": "Synthetic Grade 12 Maths",
        "video_cycle": "yes",
        "_continue": "1",
    })
    assert response.status_code == 302
    record = CampaignBrief.objects.get(title="Private disposable stage check " + suffix)
    step = get(reverse("admin:marketing_campaignbrief_change", args=[record.pk]))
    assert step.status_code == 200
    for marker in ("Drafts and review", "Reply STOP to opt out.", "38–50 s"):
        assert marker.encode() in step.content
    response = post(path, {"action": "mark_reviewed", "_selected_action": str(record.pk), "index": "0"})
    assert response.status_code == 302
    record.refresh_from_db()
    assert record.reviewed_at is not None
    staff = Client()
    assert staff.login(username=f"mkt-staff-{suffix}", password=pw)
    assert staff.get(path, secure=True, HTTP_HOST=host).status_code == 403
    c.logout()
    staff.logout()
    transaction.set_rollback(True)
assert not CampaignBrief.objects.filter(title="Private disposable stage check " + suffix).exists()
assert not users.objects.filter(username__endswith=suffix).exists()
print("MARKETING_STAGING_PRIVATE_WORKFLOW_PASSED; SYNTHETIC_RECORDS_ROLLED_BACK")
