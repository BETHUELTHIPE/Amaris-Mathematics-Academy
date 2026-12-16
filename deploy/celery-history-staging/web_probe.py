import os
from pathlib import Path
import urllib.error
import urllib.request


def run():
    global CHECK_PHASE
    CHECK_PHASE = "gunicorn"
    # Reuse this candidate's Gunicorn configuration without printing any of it.
    workers = []
    for process in Path("/proc").iterdir():
        if not process.name.isdecimal() or int(process.name) == os.getpid():
            continue
        try:
            cmd = (process / "cmdline").read_bytes().split(b"\0")
            if not any(b"/gunicorn" in part or b"gunicorn: " in part for part in cmd[:4]):
                continue
            env = dict(x.split(b"=", 1) for x in (process / "environ").read_bytes().split(b"\0") if b"=" in x)
            workers.append((int(process.name), process, env))
        except OSError:
            continue
    _, proc, env = min(workers)
    os.environb.clear()
    os.environb.update(env)
    os.chdir(os.readlink(proc / "cwd"))
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "amaris_cms.settings")
    import django
    django.setup()
    from django.conf import settings
    from django.contrib.admin import site
    from django.contrib.auth import get_user_model
    from django.core.exceptions import PermissionDenied
    from django.test import RequestFactory
    from django.urls import reverse
    from amaris_cms.celery import app
    CHECK_PHASE = "staging_database"
    project = "atyhhjwwxgzeurnwayay"
    db = settings.DATABASES["default"]
    host = db["HOST"]
    if db["ENGINE"] != "django.db.backends.postgresql" or not (
        host == f"db.{project}.supabase.co"
        or (host.endswith(".pooler.supabase.com") and db["USER"].endswith("." + project))
    ):
        raise RuntimeError("staging database guard")
    from urllib.parse import urlsplit
    CHECK_PHASE = "staging_broker"
    broker = urlsplit(app.conf.broker_url)
    if not broker.hostname or broker.scheme not in ("redis", "rediss") or broker.path != "/14":
        raise RuntimeError("staging queue guard")
    CHECK_PHASE = "admin_route"
    path = reverse("admin:amaris_automated_tasks")
    assert path == "/admin/automated-tasks/"
    factory = RequestFactory()
    admin = get_user_model()(username="synthetic-check", is_staff=True, is_superuser=True, is_active=True)
    request = factory.get(path + "?live=1", secure=True)
    request.user = admin
    CHECK_PHASE = "admin_catalog"
    response = site.automated_tasks(request)
    context = response.context_data
    assert response.status_code == 200 and len(context["rows"]) > 6
    assert int(context["schedule_count"]) == sum(len(row["schedules"]) for row in context["rows"])
    CHECK_PHASE = "worker_inspection"
    assert context["snapshot"]["status"] == "reported" and context["snapshot"]["workers"] >= 1
    CHECK_PHASE = "rds_history"
    from django.db import connections
    from django.utils import timezone
    from datetime import timedelta
    with connections["celery_history"].cursor() as cursor:
        cursor.execute("""
            SELECT current_database(), current_user, ssl
            FROM pg_stat_ssl WHERE pid = pg_backend_pid()
        """)
        assert cursor.fetchone() == ("amaris_celery_history", "amaris_celery_runtime", True)
    assert context["history"]["status"] == "available"
    scheduled = {row["name"] for row in context["rows"] if row["schedules"]}
    matches = [
        row for row in context["history"]["rows"]
        if row["state"] == "SUCCESS" and row["task_name"] in scheduled
        and row["updated_at"] >= timezone.now() - timedelta(minutes=30)
    ]
    assert matches, "No recent scheduled Celery run found"
    task_id = matches[0]["task_id"]
    request = factory.get(path, {"task_id": task_id}, secure=True)
    request.user = admin
    filtered = site.automated_tasks(request).render()
    assert len(filtered.context_data["history"]["rows"]) == 1
    assert task_id.encode() in filtered.content
    CHECK_PHASE = "admin_render"
    assert b"Task run history" in filtered.content
    CHECK_PHASE = "staff_denial"
    request.user = get_user_model()(username="synthetic-not-admin", is_staff=True, is_active=True)
    try:
        site.automated_tasks(request)
    except PermissionDenied:
        pass
    else:
        raise RuntimeError("ordinary staff were not blocked")

    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *args):
            return None

    for port, suffix, statuses in [(8080, "/health/live/", {200}), (8000, path, {302})]:
        CHECK_PHASE = "proxy_health" if port == 8080 else "backend_login_guard"
        req = urllib.request.Request(
            f"http://127.0.0.1:{port}{suffix}",
            headers={"Host": "16.171.164.5", "X-Forwarded-Host": "16.171.164.5", "X-Forwarded-Proto": "https"},
        )
        try:
            with urllib.request.build_opener(NoRedirect).open(req, timeout=4) as res:
                actual = res.status
        except urllib.error.HTTPError as err:
            actual = err.code
        assert actual in statuses, ("proxy route", actual)
    print("STAGING_CELERY_HISTORY_WEB_PRIVATE_GATE_OK")


if __name__ == "__main__":
    try:
        run()
    except Exception as exc:
        print(f"STAGING_CELERY_HISTORY_WEB_PRIVATE_GATE_FAILED {CHECK_PHASE} {type(exc).__name__}")
        raise SystemExit(1) from None
