"""Open Tutor Workflows in real Jazzmin and verify a recorded upload refreshes the chart."""

import os
import subprocess
import sys

from playwright.sync_api import expect, sync_playwright

with sync_playwright() as playwright:
    browser = playwright.chromium.launch(executable_path=os.environ["CHROME_PATH"])
    for width in (360, 1366):
        page = browser.new_page(viewport={"width": width, "height": 900})
        page.goto("http://127.0.0.1:8516/admin/")
        page.locator('input[name="username"]').fill("dashboard-admin")
        page.locator('input[name="password"]').fill(os.environ["TRACKER_FIXTURE_PASSWORD"])
        page.locator('button[type="submit"]').click()
        page.get_by_role("link", name="Tutor Workflows", exact=True).click()
        expect(page.get_by_role("heading", name="Tutor roster")).to_be_visible()
        expect(page.get_by_role("region", name="Tutor roster").get_by_text("Browser Tutor", exact=True)).to_be_visible()
        expect(page.locator('meter[aria-label^="Uploads on"]')).to_have_count(7)
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), width
        if width == 1366:
            page.evaluate("window.workflowNavigationGuard = true")
            subprocess.run(
                [
                    sys.executable,
                    "manage.py",
                    "shell",
                    "-c",
                    "from django.contrib.auth import get_user_model; from content.models import VideoAsset; "
                    'VideoAsset.objects.create(title="Chart update fixture", provider="s3", '
                    'submitted_by=get_user_model().objects.get(username="roster-tutor"))',
                ],
                check=True,
            )
            expect(page.get_by_text("Lesson video uploads · 1 in 7 days")).to_be_visible(timeout=22000)
            expect(page.get_by_role("link", name="Chart update fixture")).to_be_visible()
            assert page.evaluate("window.workflowNavigationGuard === true")
            page.get_by_role("link", name="No current booked session (1)").click()
            expect(
                page.get_by_role("region", name="Tutor roster").get_by_text("Browser Tutor", exact=True)
            ).to_be_visible()
            print("PASS: recorded video upload refreshed the chart and recent activity without reloading")
        print(f"PASS Chromium {width}px: Tutor Workflows, roster and accessible charts")
        page.close()
    browser.close()
