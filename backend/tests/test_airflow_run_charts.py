import os
from pathlib import Path
from datetime import timedelta
from unittest import skipUnless
from unittest.mock import patch

import psycopg
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import LiveServerTestCase, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from amaris_cms.airflow_runs import report, snapshot


class AirflowChartTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        users = get_user_model()
        cls.admin = users.objects.create_superuser("chart-admin")
        cls.staff = users.objects.create_user("chart-staff", is_staff=True)
        cls.student = users.objects.create_user("chart-student")

    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        self.url = reverse("admin:amaris_airflow_runs")
        self.panel = reverse("admin:amaris_airflow_runs_panel")

    def test_access_is_superuser_only_on_both_routes(self):
        for url in (self.url, self.panel):
            self.assertEqual(self.client.get(url).status_code, 302)
            self.client.force_login(self.staff)
            self.assertEqual(self.client.get(url).status_code, 403)
            self.client.force_login(self.student)
            self.assertEqual(self.client.get(url).status_code, 302)
            self.client.logout()
        self.client.force_login(self.admin)
        self.assertEqual(self.client.post(self.panel).status_code, 405)

    @override_settings(AIRFLOW_DASHBOARD_DATABASE_URL="")
    def test_disabled_does_not_fabricate_zero_runs(self):
        self.client.force_login(self.admin)
        res = self.client.get(self.url)
        self.assertContains(res, "Airflow data source not connected")
        self.assertNotContains(res, "Running now")
        self.assertIn("no-store", res["Cache-Control"])

    @override_settings(AIRFLOW_DASHBOARD_DATABASE_URL="postgresql://fixture")
    def test_unavailable_is_not_displayed_as_empty(self):
        self.client.force_login(self.admin)
        with patch("amaris_cms.airflow_runs.read_views", side_effect=psycopg.OperationalError):
            self.assertContains(self.client.get(self.panel), "temporarily unavailable")
            self.assertNotContains(self.client.get(self.panel), "No runs yet")

    def test_math_and_audience_scope(self):
        now = timezone.now()
        hour = now.replace(minute=0, second=0, microsecond=0)
        a = "amaris_student_accounts_watch"
        b = "amaris_tutor_live_classes_watch"
        rows = (
            [(a, True, "success", now), (b, False, "running", now)],
            [(a, hour, "success", 7), (a, hour, "failed", 3), (b, hour, "success", 19),
             (a, hour - timedelta(hours=24), "success", 99), ("sensitive_dag", hour, "success", 800)],
            [(a, "step_01", "success"), (b, "step_01", "running")],
        )
        student = report({"state": "live", "sampled_at": now, "rows": rows}, "student")
        tutor = report({"state": "live", "sampled_at": now, "rows": rows}, "tutor")
        self.assertEqual((len(student["bars"]), student["total_terminal"], tutor["total_terminal"]), (24, 10, 19))
        self.assertEqual(student["bars"][-1][1:], (7, 3, 70, 30))
        self.assertEqual(student["groups"][0]["steps"][0][-1], "Passed")
        self.assertEqual(student["live"], {"running": 0, "queued": 0, "paused": 1})
        self.assertEqual(tutor["live"]["running"], 1)

    @skipUnless(os.environ.get("AIRFLOW_DASHBOARD_DATABASE_URL"), "requires dedicated real Airflow metadata fixture")
    def test_real_airflow_runs_visible_but_metadata_tables_are_private(self):
        self.client.force_login(self.admin)
        real = snapshot()
        self.assertEqual(real["state"], "live")
        self.assertTrue(any(row[0] == "amaris_student_accounts_watch" and row[2] == "success"
                            for row in real["rows"][0]))
        self.assertTrue(any(row[0] == "amaris_tutor_live_classes_watch" and row[2] == "failed"
                            for row in real["rows"][0]))
        for audience, heading in [("student", "Accounts"), ("tutor", "Live classes")]:
            response = self.client.get(self.panel, {"audience": audience})
            self.assertContains(response, heading)
            self.assertContains(response, "STEP 1")
            self.assertNotContains(response, "private-fixture")
        with self.assertRaises(psycopg.errors.InsufficientPrivilege):
            with psycopg.connect(os.environ["AIRFLOW_DASHBOARD_DATABASE_URL"]) as read:
                read.execute("SELECT run_id FROM amaris_airflow.dag_run LIMIT 1")
        with psycopg.connect(os.environ["AIRFLOW_DASHBOARD_DATABASE_URL"]) as read:
            for view in ("dags_v1", "trend_v1", "steps_v1"):
                name = f"airflow_dashboard.{view}"
                grants = read.execute(
                    "SELECT has_table_privilege(%s, 'SELECT'), has_table_privilege(%s, 'INSERT'), "
                    "has_table_privilege(%s, 'UPDATE'), has_table_privilege(%s, 'DELETE')",
                    (name, name, name, name),
                ).fetchone()
                self.assertEqual(grants, (True, False, False, False))
        with self.assertRaises(psycopg.errors.InsufficientPrivilege):
            with psycopg.connect(os.environ["AIRFLOW_DASHBOARD_DATABASE_URL"]) as read:
                read.execute("UPDATE amaris_airflow.dag SET is_paused = false WHERE false")


@skipUnless(os.environ.get("CHROME") and os.environ.get("AIRFLOW_DASHBOARD_DATABASE_URL"), "real metadata browser QA")
@override_settings(SECURE_SSL_REDIRECT=False, CSRF_COOKIE_SECURE=False, SESSION_COOKIE_SECURE=False)
class AirflowChartBrowserTests(LiveServerTestCase):
    def test_sign_in_switch_audience_and_refresh_on_mobile(self):
        from playwright.sync_api import expect, sync_playwright

        get_user_model().objects.create_superuser("browser-chart-admin", password="synthetic-chart-only-password")
        with sync_playwright() as p:
            browser = p.chromium.launch(executable_path=os.environ["CHROME"], args=["--no-sandbox"])
            page = browser.new_page(viewport={"width": 390, "height": 840})
            page.goto(self.live_server_url + reverse("admin:amaris_airflow_runs"))
            page.locator('input[name="username"]').fill("browser-chart-admin")
            page.locator('input[name="password"]').fill("synthetic-chart-only-password")
            page.locator('input[name="password"]').press("Enter")
            expect(page.get_by_role("heading", name="Accounts", exact=True)).to_be_visible()
            expect(page.locator(".af-bars")).to_be_visible()
            page.get_by_role("link", name="Tutor workflows", exact=True).click()
            expect(page.get_by_role("heading", name="Live classes", exact=True)).to_be_visible()
            expect(page.locator(".af-attention").get_by_text("STEP 2", exact=True)).to_be_visible()
            with page.expect_response(lambda res: "airflow-runs/panel/?audience=tutor" in res.url, timeout=22000) as check:
                page.locator(".af-hero h2").click()
            assert check.value.ok
            assert "no-store" in check.value.headers["cache-control"]
            assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
            output = os.environ.get("AIRFLOW_CHART_ARTIFACT_DIR")
            if output:
                Path(output).mkdir(parents=True, exist_ok=True)
                page.screenshot(path=f"{output}/tutor-airflow-mobile.png", full_page=True)
                page.set_viewport_size({"width": 1440, "height": 960})
                page.get_by_role("link", name="Student workflows", exact=True).click()
                expect(page.get_by_role("heading", name="Accounts", exact=True)).to_be_visible()
                page.screenshot(path=f"{output}/student-airflow-desktop.png", full_page=True)
            browser.close()
