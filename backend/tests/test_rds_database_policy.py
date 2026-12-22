import os
import subprocess
import sys
from pathlib import Path

from django.test import SimpleTestCase

from amaris_cms.database_policy import assert_protected_database

HOST = "amaris-staging.abc123.eu-north-1.rds.amazonaws.com"


def database(**changes):
    return {
        "ENGINE": "django.db.backends.postgresql",
        "HOST": HOST,
        "USER": "amaris",
        "OPTIONS": {"sslmode": "require"},
        **changes,
    }


class RdsDatabasePolicyTests(SimpleTestCase):
    def check(self, config, host=HOST, ref=""):
        assert_protected_database(config, supabase_ref=ref, rds_host=host)

    def test_accepts_the_named_endpoint_over_tls(self):
        self.check(database())
        self.check(database(HOST=HOST.upper(), OPTIONS={"sslmode": "verify-full"}))

    def test_rejects_unsafe_or_ambiguous_configuration(self):
        cases = {
            "another RDS database": (database(HOST="amaris-production.abc123.eu-north-1.rds.amazonaws.com"), HOST, ""),
            "no TLS": (database(OPTIONS={}), HOST, ""),
            "optional TLS": (database(OPTIONS={"sslmode": "prefer"}), HOST, ""),
            "SQLite": (database(ENGINE="django.db.backends.sqlite3"), HOST, ""),
            "lookalike host": (database(HOST=HOST + ".example.test"), HOST + ".example.test", ""),
            "both providers": (database(), HOST, "projectref"),
            "neither provider": (database(), "", ""),
            "RDS while Supabase is named": (database(), "", "projectref"),
        }
        for name, (config, host, ref) in cases.items():
            with self.subTest(name), self.assertRaises(RuntimeError):
                self.check(config, host, ref)

    def load_settings(self, **changes):
        env = {
            "PATH": os.environ.get("PATH", ""),
            "DJANGO_DEBUG": "false",
            "DJANGO_SECRET_KEY": "synthetic-settings-check-value-0123456789-abcdefghijklmnop",
            "DJANGO_ALLOWED_HOSTS": "localhost",
            "DATABASE_URL": f"postgresql://amaris:synthetic@{HOST}:5432/amaris",
            "DATABASE_SSL_REQUIRED": "true",
            **changes,
        }
        return subprocess.run(
            [sys.executable, "-c", "import amaris_cms.settings"],
            cwd=Path(__file__).resolve().parents[1],
            env=env,
            capture_output=True,
            text=True,
            timeout=60,
        )

    def test_production_settings_start_only_for_the_named_endpoint(self):
        started = self.load_settings(AWS_RDS_DATABASE_HOST=HOST)
        self.assertEqual(started.returncode, 0, started.stderr)
        unnamed = self.load_settings()
        self.assertNotEqual(unnamed.returncode, 0)
        self.assertIn("AWS_RDS_DATABASE_HOST", unnamed.stderr)
