from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from amaris_cms.database_policy import enforce_staging_rds


class StagingRDSPolicyTests(TestCase):
    host = "amaris-staging-postgres-secondary.fixture.eu-north-1.rds.amazonaws.com"

    def setUp(self):
        files = self.enterContext(TemporaryDirectory())
        self.bundle = str(Path(files) / "fixture.pem")
        Path(self.bundle).touch()
        self.database = {
            "ENGINE": "django.db.backends.postgresql",
            "NAME": "amaris_app_staging",
            "USER": "amaris_app_staging",
            "PASSWORD": "test-only",
            "HOST": self.host,
            "OPTIONS": {"sslmode": "disable", "hostaddr": "192.0.2.1", "service": "wrong"},
        }

    def test_exact_role_and_host_require_verified_tls(self):
        enforce_staging_rds(self.database, self.host, self.bundle)
        self.assertEqual(self.database["PORT"], "5432")
        self.assertEqual(self.database["OPTIONS"], {"sslmode": "verify-full", "sslrootcert": self.bundle})

    def test_wrong_provider_environment_role_database_or_port_is_rejected(self):
        for override in (
            {"ENGINE": "django.db.backends.sqlite3"},
            {"HOST": "db.fixture.supabase.co"},
            {"HOST": "amaris-production-postgres.fixture.eu-north-1.rds.amazonaws.com"},
            {"HOST": self.host + ".example.net"},
            {"NAME": "amaris_airflow_staging"},
            {"USER": "postgres"},
            {"PORT": 6432},
            {"PASSWORD": ""},
        ):
            with self.subTest(override=override), self.assertRaisesRegex(RuntimeError, "approved RDS"):
                enforce_staging_rds({**self.database, **override}, self.host, self.bundle)

    def test_matching_production_rds_endpoint_is_rejected(self):
        wrong = "amaris-production-postgres.fixture.eu-north-1.rds.amazonaws.com"
        with self.assertRaisesRegex(RuntimeError, "approved RDS"):
            enforce_staging_rds({**self.database, "HOST": wrong}, wrong, self.bundle)

    def test_unavailable_ca_cannot_fall_back(self):
        for bundle in ("", "relative.pem", str(Path(self.bundle).with_name("missing.pem"))):
            with self.subTest(bundle=bundle), self.assertRaisesRegex(RuntimeError, "CA bundle"):
                enforce_staging_rds(self.database, self.host, bundle)
