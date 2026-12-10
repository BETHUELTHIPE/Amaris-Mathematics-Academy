"""Apply only the additive Assistant migration, on the exact staging database."""
import os
import sys

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "amaris_cms.settings")

import django
from django.conf import settings
from django.core.management import call_command
from django.db import connection
from django.db.migrations.executor import MigrationExecutor

from amaris_cms.database_policy import assert_supabase_database


STAGING_PROJECT = "atyhhjwwxgzeurnwayay"
TARGET = ("content", "0033_private_assistant_history")


def need(ok, detail):
    if not ok:
        raise RuntimeError(detail)


def run(action):
    need(action in ("apply", "check"), "Unexpected schema action")
    django.setup()
    assert_supabase_database(settings.DATABASES["default"], STAGING_PROJECT)
    need(connection.vendor == "postgresql", "Staging Assistant requires PostgreSQL")
    executor = MigrationExecutor(connection)
    executor.loader.check_consistent_history(connection)
    expected = [(TARGET, False)]
    plan = [(tuple(migration_key(migration)), backwards) for migration, backwards in executor.migration_plan([TARGET])]
    need(not plan or plan == expected, "Assistant migration is not the only forward migration")
    need(action == "apply" or not plan, "Assistant migration not yet applied")
    if plan:
        call_command("migrate", *TARGET, interactive=False, verbosity=0)

    fresh = MigrationExecutor(connection)
    need(TARGET in fresh.loader.applied_migrations, "Assistant migration ledger not updated")
    with connection.cursor() as cur:
        tables = ["content_assistantprofile", "content_assistantturn"]
        cur.execute(
            "SELECT relname, relrowsecurity FROM pg_class WHERE oid IN (to_regclass(%s), to_regclass(%s))",
            tables,
        )
        need(dict(cur.fetchall()) == {name: True for name in tables}, "Assistant row security not enabled")
        cur.execute("SELECT rolname FROM pg_roles WHERE rolname IN ('anon', 'authenticated', 'service_role')")
        for (role,) in cur.fetchall():
            for table in tables:
                cur.execute("SELECT has_table_privilege(%s, %s, 'SELECT, INSERT, UPDATE, DELETE')", [role, table])
                need(not cur.fetchone()[0], "Private Assistant table privileges are broader than expected")
    print("PASS_ASSISTANT_STAGING_SCHEMA", flush=True)


def migration_key(migration):
    return migration.app_label, migration.name


if __name__ == "__main__":
    try:
        run(sys.argv[1])
    except Exception as error:
        # No DSNs, bucket paths, or environment values in SSM output.
        print("Assistant migration/schema gate stopped:", type(error).__name__, flush=True)
        raise SystemExit(1) from None
