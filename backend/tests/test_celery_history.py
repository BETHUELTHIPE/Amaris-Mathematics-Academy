"""Integration tests for an explicitly provisioned, disposable PostgreSQL ledger."""

import os
import time
from datetime import timedelta
from unittest import skipUnless
from unittest.mock import MagicMock, patch
from uuid import uuid4

from celery import Celery
from celery.beat import ScheduleEntry, Scheduler
from celery.contrib.testing.worker import start_worker
from django.contrib.auth import get_user_model
from django.db import OperationalError, connections
from django.http import QueryDict
from django.test import SimpleTestCase, TransactionTestCase, override_settings
from django.urls import reverse

from amaris_cms import celery_history


class CeleryHistoryOutageTest(SimpleTestCase):
    def test_outage_pauses_recording_and_then_recovers(self):
        ledger = MagicMock()
        ledger.cursor.side_effect = OperationalError("private-endpoint")
        with (
            patch.object(celery_history, "connections", {celery_history.ALIAS: ledger}),
            patch.object(celery_history, "_paused_until", 0.0),
            patch.object(celery_history.time, "monotonic", return_value=100.0) as clock,
        ):
            with self.assertLogs(celery_history.LOGGER, "WARNING") as logs:
                celery_history.record("one", "fixture.task", "QUEUED")
                celery_history.record("two", "fixture.task", "QUEUED")
            self.assertEqual(ledger.cursor.call_count, 1)
            self.assertNotIn("private-endpoint", str(logs.output))
            ledger.cursor.side_effect = None
            clock.return_value += celery_history.FAILURE_COOLDOWN
            celery_history.record("three", "fixture.task", "QUEUED")
            self.assertEqual(ledger.cursor.call_count, 2)


@skipUnless(os.environ.get("CELERY_HISTORY_TEST_DATABASE") == "disposable", "Requires a disposable PostgreSQL ledger")
@override_settings(
    STORAGES={
        "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
        "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
    }
)
class CeleryHistoryIntegrationTest(TransactionTestCase):
    databases = {"default", "celery_history"}

    def _wait_for(self, task_id, state):
        query = QueryDict(mutable=True)
        query["task_id"] = task_id
        deadline = time.monotonic() + 12
        while time.monotonic() < deadline:
            runs = celery_history.recent_runs(query)["rows"]
            if runs and runs[0]["state"] == state:
                return runs[0]
            time.sleep(0.05)
        self.fail(f"Task {task_id} did not reach {state} in PostgreSQL")

    def test_beat_worker_retry_and_signed_in_admin(self):
        task_id = str(uuid4())
        payload = "private-student-payload"
        admin = get_user_model().objects.create_superuser("celery-reviewer", "test@example.test")
        with Celery("task-history-test", broker="memory://", set_as_current=False) as app:
            app.conf.update(task_ignore_result=True)

            @app.task(bind=True, shared=False, name="fixture.history_beat")
            def run(task, marker):
                if task.request.retries == 0:
                    raise task.retry(countdown=0)
                return marker

            entry = ScheduleEntry(
                "history-integration",
                task=run.name,
                schedule=timedelta(seconds=60),
                args=(payload,),
                options={"task_id": task_id},
                app=app,
            )
            Scheduler(app=app).apply_async(entry, advance=False)
            self._wait_for(task_id, "QUEUED")
            with start_worker(app, perform_ping_check=False, pool="solo"):
                row = self._wait_for(task_id, "SUCCESS")
            self.assertEqual(row["attempt"], 1)

        # A late delivery signal and a reconnect must leave the completed row intact.
        celery_history.record(task_id, "fixture.history_beat", "QUEUED")
        connections[celery_history.ALIAS].close()
        self.client.force_login(admin)
        response = self.client.get(
            reverse("admin:amaris_automated_tasks"),
            {
                "task_id": task_id,
                "run_state": "SUCCESS",
            },
            secure=True,
        )
        self.assertContains(response, "Task run history")
        self.assertContains(response, "fixture.history_beat")
        self.assertContains(response, task_id)
        self.assertContains(response, "SUCCESS")
        self.assertNotContains(response, payload)

    def test_older_page_and_terminal_state_order(self):
        name = f"fixture.{uuid4()}"
        for index in range(celery_history.PAGE_SIZE + 1):
            celery_history.record(f"{name}.{index}", name, "SUCCESS", attempt=1)
        first = celery_history.recent_runs(QueryDict(f"task_name={name}"))
        self.assertEqual(len(first["rows"]), celery_history.PAGE_SIZE)
        older = celery_history.recent_runs(QueryDict(first["next_url"].split("#")[0][1:]))
        self.assertEqual(len(older["rows"]), 1)
        task_id = older["rows"][0]["task_id"]
        celery_history.record(task_id, name, "STARTED", attempt=0)
        self.assertEqual(self._wait_for(task_id, "SUCCESS")["attempt"], 1)
