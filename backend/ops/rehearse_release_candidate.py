"""Check real migration operations against disposable PostgreSQL histories."""

import os

from django import setup

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "amaris_cms.settings")
setup()

from django.db import connection  # noqa: E402
from django.db.migrations.executor import MigrationExecutor  # noqa: E402

APP = "content"
PRODUCTION_MIRROR = (APP, "0018_tutor_document_categories")
STAGING_MIRROR = (APP, "0032_tutor_manual_eft_audit")
LEGACY_MAIN = (APP, "0008_announcement_media")
RECEIPT_FIELDS = (APP, "0017_liveclass_recipient_receipts")


def private_announcement_media():
    with connection.cursor() as cursor:
        cursor.execute(
            """
            SELECT relrowsecurity,
                   has_table_privilege('anon', oid, 'SELECT'),
                   has_table_privilege('authenticated', oid, 'SELECT')
            FROM pg_class
            WHERE oid = 'public.content_announcementmedia'::regclass
            """
        )
        assert cursor.fetchone() == (True, False, False)


def check_ledger(executor):
    assert LEGACY_MAIN not in executor.loader.applied_migrations
    executor.loader.check_consistent_history(connection)


def rehearse(history):
    database = connection.settings_dict
    assert database["HOST"] == "qa-postgres"
    assert database["USER"] == "qa_amaris"
    assert database["NAME"] == "rehearsal_" + history
    assert history in {"fresh", "production", "staging"}
    executor = MigrationExecutor(connection)
    all_targets = executor.loader.graph.leaf_nodes()
    fixture = None

    if history != "fresh":
        mirror = PRODUCTION_MIRROR if history == "production" else STAGING_MIRROR
        targets = [node for node in all_targets if node[0] != APP] + [mirror]
        historical_state = executor.migrate(targets)
        executor = MigrationExecutor(connection)
        check_ledger(executor)
        assert mirror in executor.loader.applied_migrations
        assert (RECEIPT_FIELDS in executor.loader.applied_migrations) == (history == "staging")
        private_announcement_media()

        announcement = historical_state.apps.get_model(APP, "Announcement").objects.create(
            title="Synthetic migration rehearsal", message="Synthetic", is_published=True
        )
        fixture = historical_state.apps.get_model(APP, "AnnouncementMedia").objects.create(
            announcement=announcement, title="Retain media", kind="pdf", file="rehearsal/retained.pdf"
        )

    forward = executor.migration_plan(all_targets)
    assert all(not backwards for _, backwards in forward)
    if history == "production":
        assert any(migration.name == RECEIPT_FIELDS[1] for migration, _ in forward)
        assert not any(migration.name == "0014_announcement_media" for migration, _ in forward)
    elif history == "staging":
        assert not forward
    assert any(migration.name == STAGING_MIRROR[1] for migration, _ in forward) == (history != "staging")

    final_state = executor.migrate(all_targets)
    executor = MigrationExecutor(connection)
    check_ledger(executor)
    assert not executor.migration_plan(all_targets)
    assert RECEIPT_FIELDS in executor.loader.applied_migrations
    assert STAGING_MIRROR in executor.loader.applied_migrations
    private_announcement_media()

    model = final_state.apps.get_model(APP, "AnnouncementMedia")
    if fixture:
        actual = model.objects.select_related("announcement").get(pk=fixture.pk)
        assert (actual.title, str(actual.file), actual.announcement.title) == (
            "Retain media",
            "rehearsal/retained.pdf",
            "Synthetic migration rehearsal",
        )
        # The pre-upgrade model can still read its original row after the forward upgrade.
        assert type(fixture).objects.get(pk=fixture.pk).title == "Retain media"
    else:
        assert not model.objects.exists()
    print(f"PASS {history}: forward migrations={len(forward)}, no pending migrations, fixture/privacy preserved")


if __name__ == "__main__":
    rehearse(os.environ["REHEARSAL_HISTORY"])
