from django.test import SimpleTestCase

from .database import STAGING_PROJECT, SUPABASE_CA, AssistantDatabaseRouter, build_connection
from .models import AssistantProfile, AssistantTurn


class AssistantConnectionTests(SimpleTestCase):
    def test_runtime_accepts_only_the_staging_assistant_role_and_strict_tls(self):
        config = build_connection(
            f"postgresql://amaris_assistant_app.{STAGING_PROJECT}:fixture@aws-0-eu-west-1.pooler.supabase.com:5432/postgres"
            "?sslmode=disable&options=-csearch_path%3Dpublic"
        )
        self.assertEqual(config["OPTIONS"]["sslmode"], "verify-full")
        self.assertEqual(config["OPTIONS"]["sslrootcert"], str(SUPABASE_CA))
        self.assertTrue(SUPABASE_CA.is_file())
        self.assertIn("search_path=amaris_assistant ", config["OPTIONS"]["options"])
        self.assertNotIn("public", config["OPTIONS"]["options"])
        self.assertEqual(config["CONN_MAX_AGE"], 0)

    def test_reject_alternate_project_unprivileged_migration_and_transaction_pooler(self):
        for url in (
            "sqlite:///history.sqlite3",
            "postgresql://postgres:fixture@db.epkcuseloinygkakxxdu.supabase.co:5432/postgres",
            f"postgresql://postgres:fixture@db.{STAGING_PROJECT}.supabase.co:5432/postgres",
            f"postgresql://amaris_assistant_app.{STAGING_PROJECT}:fixture@aws-0-eu-west-1.pooler.supabase.com:6543/postgres",
            f"postgresql://amaris_assistant_app:fixture@db.{STAGING_PROJECT}.supabase.co.example.test:5432/postgres",
        ):
            with self.subTest(url=url):
                with self.assertRaisesRegex(ValueError, "verified staging"):
                    build_connection(url)
        with self.assertRaises(ValueError):
            build_connection(
                f"postgresql://amaris_assistant_app:fixture@db.{STAGING_PROJECT}.supabase.co/postgres", migration=True
            )

    def test_routes_only_assistant_models_and_only_migrates_the_assistant_schema(self):
        router = AssistantDatabaseRouter()
        self.assertEqual(router.db_for_read(AssistantProfile), "assistant")
        self.assertEqual(router.db_for_write(AssistantTurn), "assistant")
        self.assertIsNone(
            router.db_for_read(type("Booking", (), {"_meta": type("Meta", (), {"app_label": "content"})}))
        )
        self.assertTrue(router.allow_migrate("assistant_schema", "assistant_history"))
        self.assertFalse(router.allow_migrate("assistant", "assistant_history"))
        self.assertFalse(router.allow_migrate("default", "assistant_history"))
        self.assertFalse(router.allow_migrate("assistant_schema", "content"))
        self.assertIsNone(router.allow_migrate("default", "content"))
