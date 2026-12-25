"""Crashed pages must leave a trace, and the monitoring databases must be verifiable, on a real server."""

import json
import logging
import sys
from pathlib import Path
from unittest.mock import patch

from django.test import RequestFactory, SimpleTestCase, override_settings
from psycopg.conninfo import conninfo_to_dict

from amaris_cms.airflow_runs import _trusted
from amaris_cms.celery_history_config import configure_celery_history
from amaris_cms.error_logging import CrashFilter, CrashFormatter
from amaris_cms.monitoring_admin import AmarisAdminSite
from amaris_cms.monitoring_databases import RDS_CA_BUNDLE, ca_file

RDS = "example.eu-north-1.rds.amazonaws.com"


class CrashLogTests(SimpleTestCase):
    def record(self, **extra):
        try:
            raise ValueError("student@example.test")
        except ValueError:
            row = logging.LogRecord(
                "django.request", logging.ERROR, "", 0, "Internal Server Error: %s", ("/x",), sys.exc_info()
            )
        row.__dict__.update(extra)
        return row

    def test_a_crash_is_one_line_without_student_details(self):
        request = RequestFactory().get("/orders/?email=student@example.test")
        request.correlation_reference = "AMR-1234567890"
        line = CrashFormatter().format(self.record(request=request))
        self.assertNotIn("student@example.test", line)
        self.assertNotIn("\n", line)
        found = json.loads(line)
        self.assertEqual(
            (found["level"], found["exception"], found["reference"]), ("ERROR", "ValueError", "AMR-1234567890")
        )
        self.assertIn("test_error_visibility.py", found["where"][0])

    def test_a_service_that_is_only_starting_is_not_a_crash(self):
        quiet = logging.LogRecord("django.request", logging.ERROR, "", 0, "Service Unavailable", (), None)
        quiet.status_code = 503
        self.assertFalse(CrashFilter().filter(quiet))
        self.assertTrue(CrashFilter().filter(self.record(status_code=500)))


class MonitoringDatabaseTrustTests(SimpleTestCase):
    def test_a_missing_ca_file_falls_back_to_the_bundled_one(self):
        self.assertEqual(ca_file("/app/not-in-this-image.pem"), str(RDS_CA_BUNDLE))
        self.assertEqual(ca_file(__file__), __file__)
        self.assertEqual(RDS_CA_BUNDLE.read_text().count("BEGIN CERTIFICATE"), 3)

    def test_airflow_reader_always_verifies_amazon_rds(self):
        found = conninfo_to_dict(
            _trusted(f"postgresql://reader:x@{RDS}/airflow?sslrootcert=/app/gone.pem&sslmode=require")
        )
        self.assertEqual((found["sslmode"], found["sslrootcert"]), ("verify-full", str(RDS_CA_BUNDLE)))
        local = "postgresql://reader:x@localhost/airflow"
        self.assertEqual(_trusted(local), local)

    def test_task_history_verifies_its_server_without_the_old_file(self):
        environment = {
            "CELERY_HISTORY_DATABASE_URL": f"postgresql://u:x@{RDS}/history",
            "CELERY_HISTORY_CA_FILE": "/app/gone.pem",
        }
        databases = {}
        with patch.dict("os.environ", environment):
            configure_celery_history(databases)
        options = databases["celery_history"]["OPTIONS"]
        self.assertEqual((options["sslmode"], options["sslrootcert"]), ("verify-full", str(RDS_CA_BUNDLE)))
        self.assertTrue(Path(options["sslrootcert"]).is_file())


class AirflowLinkTests(SimpleTestCase):
    @override_settings(
        AIRFLOW_MONITORING_ENABLED=False, AIRFLOW_DASHBOARD_DATABASE_URL="postgresql://reader@db/airflow"
    )
    def test_airflow_opens_the_page_that_has_data(self):
        request = RequestFactory().get("/admin/airflow/")
        request.user = type(
            "Boss", (), dict.fromkeys(("is_authenticated", "is_active", "is_staff", "is_superuser"), True)
        )()
        response = AmarisAdminSite().airflow_home(request)
        self.assertEqual((response.status_code, response.url), (302, "/admin/monitoring/airflow-runs/"))
