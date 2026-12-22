from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from celery import Celery
from celery.contrib.testing.worker import start_worker
from celery.schedules import crontab
from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.urls import reverse

from amaris_cms import celery_admin


@override_settings(
    STORAGES={
        "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
        "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
    },
)
class AutomatedTasksAdminTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        model = get_user_model()
        cls.admin = model.objects.create_superuser("task-admin", "test@example.test", "fixture-password")
        cls.staff = model.objects.create_user("not-superuser", is_staff=True)

    def setUp(self):
        self.url = reverse("admin:amaris_automated_tasks")
        celery_admin._snapshot_cache.clear()

    def tearDown(self):
        celery_admin._snapshot_cache.clear()

    def test_permission_and_safe_methods(self):
        self.assertEqual(self.client.get(self.url, secure=True).status_code, 302)
        self.client.force_login(self.staff)
        with patch.object(celery_admin, "_snapshot") as inspect_workers:
            self.assertEqual(self.client.get(self.url + "?live=1", secure=True).status_code, 403)
            self.assertNotContains(self.client.get(reverse("admin:index"), secure=True), "Automated tasks")
            self.client.force_login(self.admin)
            self.assertEqual(self.client.post(self.url, secure=True).status_code, 405)
            self.assertEqual(self.client.head(self.url + "?live=1", secure=True).status_code, 200)
            inspect_workers.assert_not_called()

    def test_catalog_and_home_navigation_need_no_broker(self):
        self.client.force_login(self.admin)
        with patch.object(celery_admin, "_snapshot") as inspect_workers:
            self.assertContains(self.client.get(reverse("admin:index"), secure=True), self.url)
            response = self.client.get(self.url, secure=True)
            self.assertContains(response, "Automated tasks")
            self.assertContains(response, "content.tasks.publish_scheduled_content")
            self.assertContains(response, "Every 60 seconds")
            self.assertContains(response, "Live worker status has not been checked")
            self.assertIn("no-store", response.headers["Cache-Control"])
            self.assertGreater(len(response.context["rows"]), 6)
            inspect_workers.assert_not_called()

    def test_worker_only_task_is_visible_without_payloads_or_commands(self):
        self.client.force_login(self.admin)
        name = "worker_only.classroom_job"
        inspector = MagicMock()
        inspector.registered.return_value = {"private-host": [name, name, {"bad": True}]}
        inspector.active.return_value = {
            "private-host": [
                {"name": name, "id": "private-job-id", "args": "private-student-email", "kwargs": "auth-key"}
            ]
        }
        inspector.reserved.return_value = {"private-host": []}
        inspector.scheduled.return_value = {
            "private-host": [{"eta": "private-time", "request": {"name": name, "kwargs": "unpublished-report"}}]
        }
        with (
            patch.object(celery_admin.app, "connection_for_read") as connect,
            patch.object(celery_admin.app.control, "inspect", return_value=inspector),
            patch.object(celery_admin.app.control, "broadcast") as control,
        ):
            first = self.client.get(self.url + "?live=1", secure=True)
            second = self.client.get(self.url + "?live=1", secure=True)
        self.assertContains(first, name)
        self.assertContains(second, name)
        self.assertEqual(first.context["snapshot"]["status"], "reported")
        row = next(row for row in first.context["rows"] if row["name"] == name)
        self.assertEqual((row["workers"], row["active"], row["reserved"], row["scheduled"]), (1, 1, 0, 1))
        for marker in ("private-job-id", "private-student-email", "auth-key", "private-host", "unpublished-report"):
            self.assertNotContains(first, marker)
            self.assertNotIn(marker, str(first.context["snapshot"]))
        connect.assert_called_once()
        inspector.active.assert_called_once_with(safe=True)
        control.assert_not_called()

    def test_partial_and_offline_are_not_a_zero_backlog_claim(self):
        self.client.force_login(self.admin)
        inspector = MagicMock()
        inspector.registered.return_value = {"one": ["worker.name"], "two": ["worker.name"]}
        inspector.active.return_value = {"one": []}
        inspector.reserved.return_value = None
        inspector.scheduled.return_value = {"one": [], "two": []}
        with (
            patch.object(celery_admin.app, "connection_for_read"),
            patch.object(celery_admin.app.control, "inspect", return_value=inspector),
        ):
            response = self.client.get(self.url + "?live=1", secure=True)
            self.assertContains(response, "Partial worker replies")
            self.assertContains(response, "does not show the broker backlog")
            item = next(row for row in response.context["rows"] if row["name"] == "worker.name")
            self.assertIsNone(item["reserved"])
            self.assertEqual(item["active"], 0)
            celery_admin._snapshot_cache.clear()
            inspector.registered.return_value = None
            inspector.active.reset_mock()
            response = self.client.get(self.url + "?live=1", secure=True)
            self.assertContains(response, "Worker status unavailable")
            self.assertContains(response, "content.tasks.publish_scheduled_content")
            inspector.active.assert_not_called()

    def test_schedule_only_tasks_remain_listed_without_arguments(self):
        self.client.force_login(self.admin)
        config = {
            "future-review": {
                "task": "review.future_task",
                "schedule": crontab(hour=7, minute=0),
                "args": ["private-note"],
                "options": {"queue": "reviews"},
            },
        }
        fixture = SimpleNamespace(
            conf=SimpleNamespace(
                beat_schedule=config,
                task_routes={},
                task_default_queue="default",
            )
        )
        with (
            patch.object(celery_admin, "app", fixture),
            patch.object(celery_admin, "_registered_here", return_value=()),
        ):
            response = self.client.get(self.url, secure=True)
        self.assertContains(response, "review.future_task")
        self.assertContains(response, "Cron 0 7")
        self.assertContains(response, "reviews")
        self.assertNotContains(response, "private-note")

    def test_real_isolated_worker_registers_in_admin(self):
        self.client.force_login(self.admin)
        with Celery("admin-task-fixture", broker="memory://", set_as_current=False) as worker_app:

            @worker_app.task(name="fixture.catalog_probe", shared=False)
            def local_task():
                return "fixture-action-not-run"

            with (
                start_worker(worker_app, perform_ping_check=False, pool="solo"),
                patch.object(celery_admin, "app", worker_app),
                patch.object(celery_admin, "REPLY_TIMEOUT", 1.5),
            ):
                response = self.client.get(self.url + "?live=1", secure=True)
        self.assertContains(response, local_task.name)
        row = next(row for row in response.context["rows"] if row["name"] == local_task.name)
        self.assertEqual((row["workers"], row["active"], row["reserved"], row["scheduled"]), (1, 0, 0, 0))
