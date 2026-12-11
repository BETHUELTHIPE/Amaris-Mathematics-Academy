"""Check the rendered risk charts and follow-up tables on mobile and desktop."""

import os

from playwright.sync_api import expect, sync_playwright

with sync_playwright() as playwright:
    browser = playwright.chromium.launch(executable_path=os.environ["CHROME_PATH"])
    for width in (360, 1366):
        page = browser.new_page(viewport={"width": width, "height": 900})
        page.goto("http://127.0.0.1:8516/admin/")
        page.locator('input[name="username"]').fill("dashboard-admin")
        page.locator('input[name="password"]').fill(os.environ["TRACKER_FIXTURE_PASSWORD"])
        page.locator('button[type="submit"]').click()
        for title, account in (("Students Customer Churn", "Learner"), ("Tutors Churn", "Fixture Tutor")):
            page.get_by_role("link", name=title, exact=True).first.click()
            expect(page.locator(".churn-intro").get_by_role("heading", name=title)).to_be_visible()
            for chart in ("Risk distribution", "Signals to investigate", "High-risk share over time"):
                expect(page.get_by_role("region", name=chart).locator("meter").first).to_be_visible()
            table = page.get_by_role("region", name="Accounts and churn signals")
            expect(table.get_by_role("link", name=account, exact=True)).to_be_visible()
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), (width, title)
        page.get_by_label("Risk level").select_option("high")
        page.get_by_role("button", name="Filter", exact=True).click()
        expect(table.get_by_role("link", name="Fixture Tutor", exact=True)).to_be_visible()
        print(f"PASS Chromium {width}px: both churn dashboards, charts and risk filters")
        page.close()
    browser.close()
