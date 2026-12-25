"""How Airflow starts on staging: who may look, which certificate the relay gets, and what is cleaned up."""

import importlib.util
import os
import sys
import tempfile
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch

from cryptography import x509

FOLDER = Path(__file__).parents[1] / "ops/shared_airflow"


def load():
    spec = importlib.util.spec_from_file_location("ecs_task", FOLDER / "ecs_task.py")
    module = importlib.util.module_from_spec(spec)
    with patch.object(sys, "path", [str(FOLDER), *sys.path]):
        spec.loader.exec_module(module)
    return module


ECS = load()


class StagingAirflowStartTests(TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)

    def environment(self):
        source = {
            "PATH": os.environ["PATH"],
            "SHARED_AIRFLOW_DATABASE_URL": "postgresql://airflow:test@db/app?sslmode=require",
            "SHARED_AIRFLOW_SCHEMA": "amaris_airflow",
            "SHARED_AIRFLOW_FERNET_KEY": "test-only",
            "SHARED_AIRFLOW_JWT_SECRET": "test-only-jwt",
            "SHARED_AIRFLOW_API_SECRET": "test-only-api",
        }
        return ECS.boot_environment(source, self.folder / "runtime")

    def test_visitors_from_the_admin_may_only_look(self):
        env = self.environment()
        self.assertEqual(env["AIRFLOW__FAB__AUTH_ROLE_PUBLIC"], "Viewer")
        self.assertEqual(env["AIRFLOW__API__BASE_URL"], "https://localhost:8443/airflow")

    def test_the_relay_gets_this_starts_certificate_and_it_lasts(self):
        relay = self.folder / "relay"
        relay.mkdir()
        (relay / "local-ca.pem").write_text("from an earlier start")
        self.environment()
        ECS.share_certificate(self.folder / "runtime", relay)
        shared = (relay / "local-ca.pem").read_bytes()
        self.assertEqual(shared, (self.folder / "runtime/local-ca.pem").read_bytes())
        self.assertNotIn(b"PRIVATE KEY", shared)
        until = x509.load_pem_x509_certificate(shared).not_valid_after_utc
        self.assertGreater(until, datetime.now(UTC) + timedelta(days=700))
        self.assertEqual([p.name for p in relay.iterdir()], ["local-ca.pem"])

    def test_old_logs_and_old_runs_are_removed(self):
        now = datetime.now(UTC)
        old, new = self.folder / "dag/old.log", self.folder / "dag/new.log"
        old.parent.mkdir()
        for path, days in ((old, 4), (new, 1)):
            path.write_text("x")
            moment = (now - timedelta(days=days)).timestamp()
            os.utime(path, (moment, moment))
        with patch.object(ECS.subprocess, "Popen") as start:
            ECS.tidy({}, now, self.folder)
        self.assertEqual([p.name for p in old.parent.iterdir()], ["new.log"])
        command = start.call_args.args[0]
        self.assertEqual(command[1:4], ["db", "clean", "--clean-before-timestamp"])
        self.assertEqual(datetime.fromisoformat(command[4]), now - timedelta(days=14))
