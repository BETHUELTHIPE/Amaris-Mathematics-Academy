"""Apply the recruitment schema to the verified staging database."""

import os

import django

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "amaris_cms.settings")
django.setup()

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.core.validators import validate_email
from django.db import connection
from django.db.migrations.executor import MigrationExecutor


def migrate():
    project = "atyhhjwwxgzeurnwayay"
    assert settings.SUPABASE_PROJECT_REF == project
    assert connection.vendor == "postgresql"
    assert os.environ["RELEASE_GIT_SHA"] == "d1bbd2663780791be45c654eb0ec359ddd753a95"
    host = connection.settings_dict["HOST"]
    user = connection.settings_dict["USER"]
    assert host == f"db.{project}.supabase.co" or (
        host.endswith(".pooler.supabase.com") and user.endswith(f".{project}")
    ), "Unexpected staging database identity"

    recipients = settings.TUTOR_APPLICATION_ADMIN_EMAILS
    assert recipients and settings.TUTOR_APPLICATION_ADMIN_BASE_URL == "https://16.171.164.5"
    for address in recipients:
        validate_email(address)
        matches = get_user_model().objects.filter(email__iexact=address, is_active=True, is_staff=True)
        admin = matches.get()
        assert admin.has_perm("content.view_tutorapplication") or admin.has_perm("content.change_tutorapplication")

    with connection.cursor() as cursor:
        cursor.execute("SET lock_timeout = '4s'")
        cursor.execute("SET statement_timeout = '45s'")
        cursor.execute("SELECT pg_try_advisory_lock(hashtext('amaris-staging-recruitment-migration'))")
        assert cursor.fetchone()[0], "Recruitment migration is already running"

    executor = MigrationExecutor(connection)
    targets = executor.loader.graph.leaf_nodes()
    plan = [(entry.app_label, entry.name, backward) for entry, backward in executor.migration_plan(targets)]
    expected = [("content", "0031_tutor_application_admin_notice", False)]
    assert plan in ([], expected), "Unexpected staging migration plan"
    call_command("migrate", interactive=False, verbosity=1)
    call_command("migrate", check_unapplied=True, interactive=False, verbosity=0)
    print("PASS: staging recruitment migration and Django administrator permissions verified.", flush=True)


if __name__ == "__main__":
    migrate()
