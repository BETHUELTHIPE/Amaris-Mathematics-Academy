"""Run inside one verified green staging backend, never the production service."""
import os
import sys
import uuid
from pathlib import Path


def configure_runtime():
    matches = []
    for base in Path("/proc").iterdir():
        if not base.name.isdecimal() or int(base.name) == os.getpid():
            continue
        try:
            args = (base / "cmdline").read_bytes().split(b"\0")
            if any(b"/gunicorn" in arg or b"gunicorn: " in arg for arg in args[:4]):
                env = dict(x.split(b"=", 1) for x in (base / "environ").read_bytes().split(b"\0") if b"=" in x)
                matches.append((int(base.name), base, env))
        except OSError:
            continue
    assert matches, "No running web process"
    _, process, env = min(matches, key=lambda item: item[0])
    os.environb.clear()
    os.environb.update(env)
    os.chdir(os.readlink(process / "cwd"))
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "amaris_cms.settings")


def main():
    configure_runtime()
    import boto3
    import django
    from django.conf import settings

    ref = "atyhhjwwxgzeurnwayay"
    conf = settings.DATABASES["default"]
    host, user = str(conf["HOST"]), str(conf["USER"])
    assert conf["ENGINE"] == "django.db.backends.postgresql"
    assert host == f"db.{ref}.supabase.co" or (host.endswith(".pooler.supabase.com") and user.endswith("." + ref))
    assert settings.ANNOUNCEMENT_AWS_STORAGE_ENABLED
    assert settings.ACADEMY_MEDIA_BUCKET == "amaris-mathematics-academy-media-stage-110156539003-eu-north-1"
    caller = boto3.client("sts", region_name="eu-north-1").get_caller_identity()
    assert caller["Account"] == "110156539003"
    assert ":assumed-role/amaris-staging-course-media-MediaTaskRole-H5dYl9GFCupC/" in caller["Arn"]
    django.setup()
    from django.contrib.auth import get_user_model
    from django.core.management import call_command
    from django.db import connection, transaction
    from django.db.migrations.executor import MigrationExecutor
    from django.test import Client
    from django.urls import reverse

    from content.zoom_attendance_views import tutor_presence_enabled

    assert not tutor_presence_enabled(), "Do not activate unverified real Zoom evidence"
    target = ("content", "0034_tutor_zoom_presence")
    with transaction.atomic():
        with connection.cursor() as cursor:
            cursor.execute("SET LOCAL lock_timeout = '2s'")
            cursor.execute("SELECT pg_try_advisory_xact_lock(342157807)")
            assert cursor.fetchone() == (True,), "Another workflow migration is active"
        if sys.argv[1:] == ["migrate"]:
            executor = MigrationExecutor(connection)
            plan = [(m.app_label, m.name, reverse_it) for m, reverse_it in executor.migration_plan([target])]
            assert all(x in {("content", "0033_announcement_storage_state", False), (*target, False)} for x in plan)
            if plan:
                call_command("migrate", *target, interactive=False, verbosity=0)
        else:
            assert sys.argv[1:] == ["verify"], "Unexpected staging gate mode"
        with connection.cursor() as cursor:
            cursor.execute("SELECT relrowsecurity FROM pg_class WHERE oid='content_tutorzoompresence'::regclass")
            assert cursor.fetchone() == (True,), "Presence table is missing row-level security"

    urls = (
        ("amaris_video_workflow", "Student video request tracker", False),
        ("amaris_student_workflows", "Student workflow trackers", True),
        ("amaris_tutor_workflows", "Tutor Workflows", True),
    )
    # Inspect through Django with real session permissions but roll back every synthetic user and session.
    with transaction.atomic():
        with connection.cursor() as cursor:
            cursor.execute("SET LOCAL statement_timeout = '4s'")
        group = uuid.uuid4().hex
        u = get_user_model().objects
        admin = u.create_superuser(f"qa-dashboard-admin-{group}")
        staff = u.create_user(f"qa-dashboard-staff-{group}", is_staff=True)
        headers = {"HTTP_HOST": "16.171.164.5", "secure": True}
        guest = Client()
        limited = Client()
        limited.force_login(staff)
        signed = Client()
        signed.force_login(admin)
        for key, expected, has_poll in urls:
            url = reverse(f"admin:{key}")
            assert guest.get(url, **headers).status_code == 302
            assert limited.get(url, **headers).status_code == 403
            page = signed.get(url, **headers)
            assert page.status_code == 200 and expected.encode() in page.content and "no-store" in page["Cache-Control"]
            if has_poll:
                fragment = signed.get(url, {"fragment": "1"}, **headers)
                assert fragment.status_code == 200 and fragment["X-Amaris-Workflow-Fragment"] == "1"
        transaction.set_rollback(True)
    assert not u.filter(username__endswith=group).exists(), "Disposable dashboard identities were not rolled back"
    print("PASS_STAGE_DASHBOARDS_PERMISSION_AND_MIGRATION", flush=True)


if __name__ == "__main__":
    main()
