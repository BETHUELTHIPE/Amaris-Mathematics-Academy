"""One-time, explicitly scoped migration. Never migrates the default database."""

import os

from django.core.management import BaseCommand, CommandError, call_command
from django.db import DatabaseError, connections, transaction
from django.db.migrations.executor import MigrationExecutor
from django.db.migrations.recorder import MigrationRecorder
from django.db.utils import ConnectionHandler

from assistant_history.database import MIGRATION_ALIAS, RUNTIME_ROLE, SCHEMA, build_connection

TARGET = ("assistant_history", "0001_private_history")
LOCK = 6_110_270_417_032
TABLES = ("assistant_history_assistantprofile", "assistant_history_assistantturn")


def prepare_connection(connection):
    """Use one transaction, with no default/public search path or other app migration."""
    quoted_schema = connection.ops.quote_name(SCHEMA)
    quoted_role = connection.ops.quote_name(RUNTIME_ROLE)
    with transaction.atomic(using=MIGRATION_ALIAS):
        with connection.cursor() as cursor:
            cursor.execute("SELECT pg_try_advisory_xact_lock(%s)", [LOCK])
            if not cursor.fetchone()[0]:
                raise CommandError("Another Assistant migration is in progress.")
            cursor.execute(
                "SELECT rolcanlogin AND NOT (rolsuper OR rolbypassrls OR rolcreatedb OR rolcreaterole "
                "OR rolreplication "
                "OR rolinherit) AND NOT EXISTS ("
                "SELECT 1 FROM pg_auth_members WHERE member = pg_roles.oid) "
                "FROM pg_roles WHERE rolname=%s",
                [RUNTIME_ROLE],
            )
            if cursor.fetchone() != (True,):
                raise CommandError("Create the dedicated, non-privileged Assistant login role first.")
            cursor.execute(f"CREATE SCHEMA IF NOT EXISTS {quoted_schema}")
            cursor.execute(
                "SELECT current_schema()=%s AND (SELECT nspowner=to_regrole(current_user) "
                "FROM pg_namespace WHERE nspname=%s)",
                [SCHEMA, SCHEMA],
            )
            if cursor.fetchone() != (True,):
                raise CommandError("The exact Assistant schema must belong to the migration role.")
            cursor.execute("SELECT rolname FROM pg_roles WHERE rolname IN ('anon', 'authenticated', 'service_role')")
            excluded = ["PUBLIC", *(connection.ops.quote_name(role) for (role,) in cursor.fetchall())]
            cursor.execute(f"REVOKE ALL ON SCHEMA {quoted_schema} FROM {', '.join([*excluded, quoted_role])}")
            cursor.execute(f"GRANT USAGE ON SCHEMA {quoted_schema} TO {quoted_role}")

        executor = MigrationExecutor(connection)
        executor.loader.check_consistent_history(connection)
        if any(app != "assistant_history" for app, _ in executor.loader.applied_migrations):
            raise CommandError("Assistant schema unexpectedly contains another app's migration history.")
        plan = [
            ((migration.app_label, migration.name), backwards)
            for migration, backwards in executor.migration_plan([TARGET])
        ]
        if plan not in ([], [(TARGET, False)]):
            raise CommandError("Only the approved additive Assistant migration may run.")
        if plan:
            call_command("migrate", *TARGET, database=MIGRATION_ALIAS, interactive=False, verbosity=0)
        if TARGET not in MigrationRecorder(connection).applied_migrations():
            raise CommandError("The Assistant migration was not recorded.")
        with connection.cursor() as cursor:
            cursor.execute(
                f"REVOKE ALL ON TABLE {quoted_schema}.django_migrations FROM {', '.join([*excluded, quoted_role])}"
            )
            for table in TABLES:
                cursor.execute(
                    "SELECT c.relrowsecurity AND c.relowner=to_regrole(current_user) "
                    "FROM pg_class c WHERE c.oid = to_regclass(%s)",
                    [f"{SCHEMA}.{table}"],
                )
                if cursor.fetchone() != (True,):
                    raise CommandError("Assistant table ownership and row security could not be verified.")
                cursor.execute(
                    "SELECT has_table_privilege(%s,%s,'SELECT') AND has_table_privilege(%s,%s,'INSERT') "
                    "AND has_table_privilege(%s,%s,'UPDATE') AND NOT has_table_privilege(%s,%s,'DELETE')",
                    [RUNTIME_ROLE, f"{SCHEMA}.{table}"] * 4,
                )
                if cursor.fetchone() != (True,):
                    raise CommandError("The Assistant runtime role does not have the expected limited access.")


class Command(BaseCommand):
    help = "Prepare only the private Assistant PostgreSQL schema on the verified staging project."
    requires_system_checks = []

    def handle(self, *args, **options):
        try:
            config = build_connection(os.environ.get("AMARIS_ASSISTANT_MIGRATION_DATABASE_URL", ""), migration=True)
        except ValueError:
            raise CommandError("No verified staging Assistant migration connection is configured.") from None
        if MIGRATION_ALIAS in connections.databases:
            raise CommandError("The Assistant migration connection is unexpectedly already configured.")
        normalized = ConnectionHandler({"default": config}).settings["default"]
        connections.databases[MIGRATION_ALIAS] = normalized
        try:
            prepare_connection(connections[MIGRATION_ALIAS])
        except DatabaseError:
            raise CommandError("Assistant database preparation failed; no default database was changed.") from None
        finally:
            connections[MIGRATION_ALIAS].close()
        self.stdout.write(
            self.style.SUCCESS("Assistant staging schema is ready; the default database was not migrated.")
        )
