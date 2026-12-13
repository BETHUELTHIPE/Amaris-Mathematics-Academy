"""Set explicit RLS policies for the single Django service role on Amaris staging RDS."""
from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import connection, transaction

DATABASE = "amaris_app_staging"
RUNTIME = "amaris_app_staging"
MIGRATOR = "amaris_app_staging_migrator"
POLICY = "amaris_app_staging_service_only"
TABLES = frozenset(
    "content_" + name
    for name in (
        "announcementmedia", "course", "coursemodule", "enrollment", "lesson",
        "libraryresource", "liveclassbooking", "mathactivityreview", "mathlessonwatch",
        "mathtutoractivity", "mathtutorasset", "mathtutorgeneration",
        "mathtutorguardianauthorization", "mathtutorpresence", "payment",
        "resourceasset", "tutoracademicrecord", "tutorapplication",
        "tutorapplicationdocument", "tutoravailabilityslot", "tutorcontract",
        "tutorcourseassignment", "tutorearning", "tutorpaymentprofile", "tutorpayout",
        "tutorpersonnelrecord", "tutorzoompresence", "videoasset", "videorequest",
        "videorequestdocument", "webvitalbucket", "youtubelessoncopy",
    )
)


class Command(BaseCommand):
    help = "Provision narrowly scoped database row policies after migrating the dedicated AWS staging database."

    def handle(self, *args, **options):
        if not getattr(settings, "DATABASE_RDS_REQUIRED", False) or connection.vendor != "postgresql":
            raise CommandError("This command is for the protected AWS staging RDS database only.")
        q = connection.ops.quote_name
        with transaction.atomic(), connection.cursor() as cursor:
            cursor.execute("SELECT current_database(), current_user")
            if cursor.fetchone() != (DATABASE, MIGRATOR):
                raise CommandError("Use the dedicated staging database and its migration role only.")

            cursor.execute(
                "SELECT rolcanlogin, rolsuper, rolbypassrls, rolcreatedb, rolcreaterole, rolreplication "
                "FROM pg_roles WHERE rolname = %s",
                [RUNTIME],
            )
            if cursor.fetchone() != (True, False, False, False, False, False):
                raise CommandError("The database runtime role is missing or exceeds its allowed privileges.")

            cursor.execute(
                "SELECT c.relname FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
                "WHERE n.nspname='public' AND c.relrowsecurity AND c.relkind IN ('r','p')"
            )
            if {row[0] for row in cursor.fetchall()} != TABLES:
                raise CommandError("RLS table set differs from the reviewed staging manifest; do not grant access.")

            cursor.execute(
                "SELECT tablename, policyname, roles, cmd, permissive, qual, with_check FROM pg_policies "
                "WHERE schemaname='public'",
            )
            policy_rows = cursor.fetchall()
            current = {
                row[0]: (row[1], list(row[2]), *row[3:]) for row in policy_rows
            }
            expected = (POLICY, [RUNTIME], "ALL", "PERMISSIVE", "true", "true")
            if len(current) != len(policy_rows) or set(current) - TABLES or any(value != expected for value in current.values()):
                raise CommandError("An existing runtime policy differs from the reviewed policy.")

            for table in sorted(TABLES - set(current)):
                cursor.execute(
                    f"CREATE POLICY {q(POLICY)} ON {q('public')}.{q(table)} "
                    f"AS PERMISSIVE FOR ALL TO {q(RUNTIME)} USING (true) WITH CHECK (true)"
                )
        self.stdout.write(self.style.SUCCESS(f"AWS staging runtime role verified on {len(TABLES)} protected tables."))
