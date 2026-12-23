import os
from pathlib import Path
import urllib.error
import urllib.request


def run():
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
    project = "atyhhjwwxgzeurnwayay"
    db = settings.DATABASES["default"]
    host = db["HOST"]
    if db["ENGINE"] != "django.db.backends.postgresql" or not (
        host == f"db.{project}.supabase.co"
        or (host.endswith(".pooler.supabase.com") and db["USER"].endswith("." + project))
    ):
        raise RuntimeError("staging database guard")
    import sys
    from django.db import connection, transaction
    from django.db.migrations.executor import MigrationExecutor
    baseline = ("content", "0037_library_storage_routing")
    target = ("content", "0051_protect_new_private_tables")
    # The exact upgrade rehearsed on made-up data in staging's layout.
    rehearsed = set("""0035_private_math_vault 0036_math_tutor_daily_quota 0038_math_guardian_authorization 0037_math_tutor_class_activity 0039_merge_math_activity_guardian 0040_math_activity_review 0041_math_tutor_presence 0041_math_activity_workflow 0042_merge_ai_tutor_workflow_presence 0043_math_lesson_watch 0044_math_correction_quality 0044_math_correction_notifications 0045_merge_verified_correction 0046_math_topic_request 0047_math_topic_duration 0048_math_asset_curriculum 0034_tutorteachingscope 0049_merge_curriculum_scope_ai_tutor 0050_merge_library_storage_routing 0051_protect_new_private_tables""".split())
    history = ("assistant_history", "0001_private_history")

    def pending(executor):
        rows = executor.migration_plan(executor.loader.graph.leaf_nodes())
        assert not any(back for _, back in rows), "backward migration"
        return {(m.app_label, m.name) for m, _ in rows} - {history}

    assert connection.vendor == "postgresql"
    assert settings.AMARIS_TUTOR_LIBRARY_AWS_WRITES is False
    assert settings.AMARIS_VIDEO_REQUEST_DOCUMENTS_AWS is False
    assert not settings.AMARIS_MATH_TUTOR_ENABLED
    assert os.getenv("PAYFAST_MODE", "").strip().lower() in ("test", "sandbox") and os.getenv("PAYSTACK_ENABLED", "false").lower() != "true"
    if sys.argv[1:] == ["--migrate"]:
        with transaction.atomic():
            with connection.cursor() as cursor:
                cursor.execute("SET LOCAL lock_timeout = '5s'")
                cursor.execute("SET LOCAL statement_timeout = '20s'")
                cursor.execute("SELECT pg_try_advisory_xact_lock(%s)", [1771325416])
                assert cursor.fetchone()[0], "migration lock is busy"
            executor = MigrationExecutor(connection)
            executor.loader.check_consistent_history(connection)
            assert baseline in executor.loader.applied_migrations, "live baseline"
            todo = pending(executor)
            assert todo in ({("content", n) for n in rehearsed}, set()), "unexpected migration plan"
            if todo:
                from django.core.management import call_command
                call_command("migrate", *target, interactive=False, verbosity=0)
        print("STAGING_STUDENT_TUTOR_COMPATIBLE_SCHEMA_OK")
        return
    assert sys.argv[1:] == ["--inspect"]
    with transaction.atomic():
        with connection.cursor() as cursor:
            cursor.execute("SET TRANSACTION READ ONLY")
            cursor.execute("SET LOCAL statement_timeout = '10s'")
        executor = MigrationExecutor(connection)
        executor.loader.check_consistent_history(connection)
        assert target in executor.loader.applied_migrations
        assert not pending(executor)
        from content.models import StudentRecord, TutorTeachingScope
        list(StudentRecord.objects.all()[:5]), TutorTeachingScope.objects.count()
    from content.library_storage import RoutedLibraryStorage
    from content.library_models import LibraryResource
    assert isinstance(LibraryResource._meta.get_field("file").storage, RoutedLibraryStorage)
    assert reverse("student-curriculum").endswith("/student/curriculum/")
    from urllib.parse import urlsplit
    broker = urlsplit(app.conf.broker_url)
    if not broker.hostname or broker.scheme not in ("redis", "rediss") or broker.path != "/14":
        raise RuntimeError("staging queue guard")
    path = reverse("admin:amaris_automated_tasks")
    assert path == "/admin/automated-tasks/"
    factory = RequestFactory()
    admin = get_user_model()(username="synthetic-check", is_staff=True, is_superuser=True, is_active=True)
    request = factory.get(path + "?live=1", secure=True)
    request.user = admin
    response = site.automated_tasks(request)
    context = response.context_data
    assert response.status_code == 200
    assert len(context["rows"]) > 6 and context["schedule_count"] >= 1
    assert context["snapshot"]["status"] == "reported" and context["snapshot"]["workers"] >= 1
    assert response.render().content.count(b"Automated tasks") >= 1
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

    for port, suffix, statuses in [(8080, "/health/live/", {200}), (8080, "/dashboard/complaint-or-suggestion", {200, 302, 303, 307, 308}), (8080, "/login", {200}), (8080, path, {302})]:
        req = urllib.request.Request(
            f"http://127.0.0.1:{port}{suffix}",
            headers={"Host": "16.171.164.5", "X-Forwarded-Proto": "https"},
        )
        try:
            with urllib.request.build_opener(NoRedirect).open(req, timeout=4) as res:
                actual = res.status
        except urllib.error.HTTPError as err:
            actual = err.code
        assert actual in statuses, ("proxy route", actual)
    print("STAGING_STUDENT_TUTOR_PRIVATE_GATE_OK")


if __name__ == "__main__":
    try:
        run()
    except Exception as exc:
        import traceback
        lines = [str(f.lineno) for f in traceback.extract_tb(exc.__traceback__) if f.name == "run"]
        print("STAGING_STUDENT_TUTOR_PRIVATE_GATE_FAILED " + type(exc).__name__, "line", *lines)
        raise SystemExit(1) from None
