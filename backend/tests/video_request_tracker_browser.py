"""Chromium smoke test; run only with the isolated CI fixture and local Django server."""

import os
import re

from playwright.sync_api import expect, sync_playwright


def verify_tracker():
    origin = "http://127.0.0.1:8512"
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=os.environ["CHROME_PATH"])
        for width in (360, 1366):
            page = browser.new_page(viewport={"width": width, "height": 900})
            page.set_default_timeout(8000)
            page.goto(f"{origin}/admin/")
            page.locator('input[name="username"]').fill("tracker-local-browser")
            page.locator('input[name="password"]').fill(os.environ["TRACKER_FIXTURE_PASSWORD"])
            page.locator('button[type="submit"], input[type="submit"]').click()
            page.get_by_role("link", name="Track student video requests").click()
            expect(page.get_by_text("Enabled for requester", exact=True)).to_be_visible()
            expect(page.get_by_text("Demo Student", exact=True)).to_be_visible()
            expect(page.get_by_text("Private upload reference recorded", exact=True)).to_be_visible()
            assert "private/browser-fixture-key.mp4" not in page.content()
            assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth"), width

            region = page.get_by_role("region", name="Video request results")
            region.focus()
            expect(region).to_be_focused()
            page.get_by_label("Ticket or request reference").fill("wrong")
            page.get_by_role("button", name="Filter").click()
            expect(page.get_by_text("No video requests match these filters.")).to_be_visible()
            page.get_by_role("link", name="Clear").click()
            page.get_by_role("link", name="fixture-browser", exact=True).click()
            expect(page).to_have_url(re.compile(r"/admin/content/videorequest/[^/]+/change/$"))
            print(f"PASS Chromium {width}px: login, tracker, filter, keyboard focus, record link")
            page.close()
        browser.close()


if __name__ == "__main__":
    verify_tracker()
