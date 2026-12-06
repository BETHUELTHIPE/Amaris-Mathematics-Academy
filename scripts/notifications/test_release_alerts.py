"""Offline contract tests for protected Amaris notification workflows."""
import importlib.util
import unittest
from pathlib import Path

MODULE_PATH = Path(__file__).with_name("release_alerts.py")
spec = importlib.util.spec_from_file_location("release_alerts", MODULE_PATH)
alerts = importlib.util.module_from_spec(spec)
spec.loader.exec_module(alerts)


class NotificationTests(unittest.TestCase):
    def test_lighthouse_failure_and_success_are_reported_separately(self):
        event = {"workflow_run": {
            "id": 42, "name": "Browser LCP CLS and Mobile Responsiveness",
            "head_branch": "perf/test", "head_sha": "abc123456789",
            "conclusion": "failure", "status": "completed",
            "html_url": "https://github.com/example/actions/runs/42",
        }}
        calls = []

        def failed_jobs(url, token):
            calls.append((url, token))
            return {"jobs": [{"name": "browser-performance",
                              "steps": [{"name": "Run existing strict mobile Lighthouse",
                                         "conclusion": "failure"}]}]}

        subject, body = alerts.lighthouse_summary(event, "token-not-logged", fetch=failed_jobs)
        self.assertIn("FAILED", subject)
        self.assertIn("Overall CI workflow: FAILURE", body)
        self.assertIn("actions/runs/42", body)
        self.assertEqual(len(calls), 1)
        self.assertNotIn("token-not-logged", body)

        def passed_jobs(_url, _token):
            return {"jobs": [{"name": "browser-performance", "steps": [
                {"name": "Run existing strict mobile Lighthouse", "conclusion": "success"}]}]}

        subject, body = alerts.lighthouse_summary(event, "ignored", fetch=passed_jobs)
        self.assertIn("PASSED", subject)
        self.assertIn("Step results:", body)
        self.assertIn("Overall CI workflow: FAILURE", body)

        def not_run_jobs(_url, _token):
            return {"jobs": [{"name": "frontend", "steps": [
                {"name": "Install dependencies", "conclusion": "failure"},
                {"name": "Lighthouse CI", "conclusion": "skipped"}]}]}

        subject, body = alerts.lighthouse_summary(event, "ignored", fetch=not_run_jobs)
        self.assertIn("NOT RUN", subject)
        self.assertIn("skipped", body)

    def test_html_and_plain_notifications_use_the_letterhead(self):
        text, html = alerts.letterhead_parts("CI result", "Synthetic <result>")
        self.assertIn("27 Tshivhase Street", text)
        self.assertIn("27 Tshivhase Street", html)
        self.assertIn("amaris-academy-icon-192.png", html)
        self.assertIn("Synthetic &lt;result&gt;", html)
        self.assertIn("Synthetic <result>", text)

    def test_email_header_safety_and_recipients(self):
        self.assertEqual(alerts.recipients("person@example.com, other@example.org"),
                         ["person@example.com", "other@example.org"])
        self.assertEqual(alerts.clean("unsafe\r\n Bcc: injected"), "unsafe Bcc: injected")


if __name__ == "__main__":
    unittest.main()
