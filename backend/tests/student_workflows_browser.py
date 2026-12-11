"""Exercise real Jazzmin navigation and automatic updates using isolated fixtures."""

import os
import subprocess
import sys

from playwright.sync_api import expect, sync_playwright


def check_workflows():
    origin = "http://127.0.0.1:8514"
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=os.environ["CHROME_PATH"])
        for width in (360, 1366):
            page = browser.new_page(viewport={"width": width, "height": 900})
            page.goto(f"{origin}/admin/")
            page.locator('input[name="username"]').fill("workflow-browser")
            page.locator('input[name="password"]').fill(os.environ["TRACKER_FIXTURE_PASSWORD"])
            page.locator('button[type="submit"]').click()
            page.get_by_role("link", name="Student workflow trackers", exact=True).click()
            expect(page.get_by_role("heading", name="Class bookings and reminders", exact=True)).to_be_visible()
            expect(page.get_by_role("heading", name="Library publication", exact=True)).to_be_visible()
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), width
            student = page.get_by_text("Browser Learner", exact=True)
            expect(student).to_be_visible()
            page.get_by_role("button", name="Pause live refresh").click()
            expect(page.get_by_role("status")).to_have_text("Live refresh paused.")
            page.get_by_role("link", name="Open Student profiles tracker").click()
            title = page.get_by_role("heading", name="Student profiles", exact=True)
            expect(title.last).to_be_visible()
            if width == 1366:
                expect(page.get_by_text("Active profile", exact=True)).to_be_visible()
                navs = []
                page.on(
                    "framenavigated",
                    lambda frame, log=navs, main=page.main_frame: log.append(frame.url) if frame == main else None,
                )
                subprocess.run(
                    [
                        sys.executable,
                        "manage.py",
                        "shell",
                        "-c",
                        "from content.models import StudentRecord; "
                        'StudentRecord.objects.filter(email="browser-student@example.test").update(is_active=False)',
                    ],
                    check=True,
                )
                expect(page.get_by_text("Inactive profile", exact=True)).to_be_visible(timeout=22000)
                assert not navs, navs
                print("PASS: stored update displayed automatically without a page reload")
                page.context.clear_cookies()
                expect(page.get_by_role("status")).to_contain_text("Admin access ended", timeout=22000)
                expect(student).to_have_count(0)
                print("PASS: expired Admin session clears the live snapshot")
            print(f"PASS Chromium {width}px: Admin login, tracker navigation, mobile layout, pause control")
            page.close()
        browser.close()


if __name__ == "__main__":
    check_workflows()
