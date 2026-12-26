"""Runs inside a new backend container, before visitors reach it. release.py sends it there.

python - test|migrate ADDRESS DATABASE PAYFAST_MODE

Prints only fixed words, because release.py shows lines that start with PROBE in a public log.
"""

import os
import sys
import traceback
import urllib.error
import urllib.request
from pathlib import Path

# The running version keeps using the database after a change, so nothing it needs may be taken away.
TAKES_AWAY = {"RemoveField", "DeleteModel", "RenameField", "RenameModel", "AlterModelTable", "RunSQL"}
SEPARATE = {"assistant_history", "celery_history"}
LOCK = 1771325416


def use_website_settings():
    """The start script builds some settings, so copy them from the running web server."""
    servers = []
    for process in Path("/proc").iterdir():
        if not process.name.isdecimal() or int(process.name) == os.getpid():
            continue
        try:
            if b"gunicorn" in (process / "cmdline").read_bytes():
                pairs = (process / "environ").read_bytes().split(b"\0")
                servers.append((int(process.name), process, dict(p.split(b"=", 1) for p in pairs if b"=" in p)))
        except OSError:
            continue
    _, process, settings = min(servers, key=lambda row: row[0])
    os.environb.clear()
    os.environb.update(settings)
    os.chdir(os.readlink(process / "cwd"))
    sys.path.insert(0, os.getcwd())


def waiting(connection):
    from django.db.migrations.executor import MigrationExecutor

    executor = MigrationExecutor(connection)
    executor.loader.check_consistent_history(connection)
    plan = executor.migration_plan(executor.loader.graph.leaf_nodes())
    return [migration for migration, _ in plan if migration.app_label not in SEPARATE]


def taken_away(migrations):
    return sorted({type(op).__name__ for m in migrations for op in m.operations} & TAKES_AWAY)


def migrate(connection):
    from django.core.management import call_command
    from django.db import transaction

    with transaction.atomic():
        with connection.cursor() as cursor:
            cursor.execute("set local lock_timeout = '5s'")
            cursor.execute("set local statement_timeout = '60s'")
            cursor.execute("select pg_try_advisory_xact_lock(%s)", [LOCK])
            assert cursor.fetchone()[0], "another release is changing the database"
        todo = waiting(connection)
        assert not taken_away(todo), "a change would break the running version"
        for app in sorted({m.app_label for m in todo}):
            call_command("migrate", app, interactive=False, verbosity=0)
    print("PROBE database changes applied", len(todo))


def page(path, host):
    class Stay(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *args):
            return None

    request = urllib.request.Request(
        "http://127.0.0.1:8080" + path, headers={"Host": host, "X-Forwarded-Proto": "https"}
    )
    try:
        with urllib.request.build_opener(Stay).open(request, timeout=10) as reply:
            return reply.status
    except urllib.error.HTTPError as error:
        return error.code


def run(mode, address, database, payfast):
    from django.apps import apps
    from django.conf import settings
    from django.db import connection

    from content.services.payments import _payfast_mode

    db = settings.DATABASES["default"]
    assert db["NAME"] == database and db["HOST"].endswith(".rds.amazonaws.com"), "wrong database"
    assert settings.PUBLIC_SITE_URL == address and not settings.DEBUG, "wrong address"
    assert _payfast_mode() == payfast, "wrong PayFast mode"
    with connection.cursor() as cursor:
        cursor.execute("select ssl from pg_stat_ssl where pid = pg_backend_pid()")
        assert cursor.fetchone()[0], "the database connection is not encrypted"
    if mode == "migrate":
        migrate(connection)
    assert not waiting(connection), "database changes are waiting"
    for model in apps.get_models():
        if model._meta.managed and model._meta.app_label not in SEPARATE:
            list(model._default_manager.using("default").all()[:1])
    print("PROBE every table can be read")
    host = address.split("://", 1)[1]
    moved = {301, 302, 303, 307, 308}
    for path, wanted in (
        ("/health/ready/", {200}),
        ("/", {200}),
        ("/courses", {200}),
        ("/login", {200}),
        ("/admin/login/", {200}),
        ("/api/v1/courses/?page_size=1", {200}),
        ("/dashboard", {200} | moved),
        ("/admin/", moved),
        ("/api/schema/", {401, 403}),
    ):
        code = page(path, host)
        print("PROBE page", code)
        assert code in wanted, "a page does not open"


if __name__ == "__main__":
    try:
        use_website_settings()
        os.environ.setdefault("DJANGO_SETTINGS_MODULE", "amaris_cms.settings")
        import django

        django.setup()
        run(*sys.argv[1:])
    except Exception as error:
        line = traceback.extract_tb(error.__traceback__)[-1].lineno
        why = str(error) if isinstance(error, AssertionError) else type(error).__name__
        print("PROBE FAILED line", line, why)
        raise SystemExit(1) from None
    print("PROBE PASSED")
