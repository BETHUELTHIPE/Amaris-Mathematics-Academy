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
    from django.db.migrations.operations.special import SeparateDatabaseAndState
    from django.db.migrations.operations.fields import AddField, AlterField
    baseline = ("content", "0034_tutor_zoom_presence")
    required = (("content", "0035_library_exam_document_types"),
                ("content", "0036_student_curriculum_scope"),
                ("content", "0037_library_storage_routing"))
    allowed = required[-1]
    preserved = {("assistant_history", "0001_private_history")}

    def scoped_plan(executor):
        plan = executor.migration_plan([allowed])
        target = {(m.app_label, m.name, backwards) for m, backwards in plan}
        all_pending = {(m.app_label, m.name, backwards)
                       for m, backwards in executor.migration_plan(executor.loader.graph.leaf_nodes())}
        assert all_pending - target <= {(a,n,False) for a,n in preserved}, "unexpected unrelated migration"
        return plan

    def fields_are_rollback_compatible():
        with connection.cursor() as cursor:
            cursor.execute("""
                SELECT table_name, column_default, is_nullable
                FROM information_schema.columns
                WHERE table_schema=current_schema() AND column_name='curriculum'
                  AND table_name IN ('content_libraryresource','content_studentrecord')
                ORDER BY table_name
            """)
            rows = cursor.fetchall()
            assert len(rows) == 2, "curriculum columns"
            assert all(str(default).startswith("''::") and nullable == "NO"
                       for _, default, nullable in rows), "legacy defaults"

    def verify_only_known_operations(migration):
        ops = migration.operations
        if migration.name == required[0][1]:
            op, = ops
            assert isinstance(op, AlterField) and (op.model_name, op.name, op.field.max_length) == ("libraryresource", "resource_type", 20)
        elif migration.name == required[1][1]:
            a, b, level = ops
            assert all(isinstance(op, AddField) and op.name == "curriculum"
                       and op.field.max_length == 16 and op.field.db_default == "" and op.field.default == ""
                       and not op.field.null for op in (a,b))
            assert (a.model_name,b.model_name) == ("libraryresource","studentrecord")
            assert isinstance(level, AlterField) and (level.model_name, level.name, level.field.max_length) == ("libraryresource","level",100)
        else:
            assert migration.name == allowed[1]
            state_only, = ops
            assert isinstance(state_only, SeparateDatabaseAndState) and not state_only.database_operations
            state, = state_only.state_operations
            assert isinstance(state, AlterField) and state.model_name == "libraryresource" and state.name == "file"
    assert connection.vendor == "postgresql"
    assert settings.AMARIS_TUTOR_LIBRARY_AWS_WRITES is False
    assert settings.VIDEO_REQUEST_DOCUMENTS_AWS_ENABLED is False
    if sys.argv[1:] == ["--migrate"]:
        with transaction.atomic():
            with connection.cursor() as cursor:
                cursor.execute("SET LOCAL lock_timeout = '3s'")
                cursor.execute("SET LOCAL statement_timeout = '12s'")
                cursor.execute("SELECT pg_try_advisory_xact_lock(%s)", [1771325416])
                assert cursor.fetchone()[0], "migration lock is busy"
            executor = MigrationExecutor(connection)
            executor.loader.check_consistent_history(connection)
            assert baseline in executor.loader.applied_migrations, "live baseline"
            plan = scoped_plan(executor)
            pending = tuple((m.app_label, m.name) for m, _ in plan)
            assert pending in (required,required[1:],required[2:],()), "unexpected migration plan"
            assert not any(back for _, back in plan), "backward migration"
            for migration, _ in plan:
                verify_only_known_operations(migration)
            if plan:
                executor.migrate([allowed], plan=plan)
            fields_are_rollback_compatible()
        print("STAGING_STUDENT_TUTOR_COMPATIBLE_SCHEMA_OK")
        return
    assert sys.argv[1:] == ["--inspect"]
    with transaction.atomic():
        with connection.cursor() as cursor:
            cursor.execute("SET TRANSACTION READ ONLY")
            cursor.execute("SET LOCAL statement_timeout = '10s'")
        executor = MigrationExecutor(connection)
        executor.loader.check_consistent_history(connection)
        assert allowed in executor.loader.applied_migrations
        assert not scoped_plan(executor)
        fields_are_rollback_compatible()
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

    for port, suffix, statuses in [(8080, "/health/live/", {200}), (8080, "/login", {200}), (8080, path, {302})]:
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
        print("STAGING_STUDENT_TUTOR_PRIVATE_GATE_FAILED " + type(exc).__name__)
        raise SystemExit(1) from None
