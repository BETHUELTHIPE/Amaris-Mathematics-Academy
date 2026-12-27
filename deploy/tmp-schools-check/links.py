"""TEMPORARY: follows the two links to the schools page on staging, as a visitor."""

from playwright.sync_api import expect, sync_playwright

SITE = "https://16.171.164.5"
with sync_playwright() as driver:
    browser = driver.chromium.launch()
    for name, width, height in (("computer", 1440, 900), ("phone", 390, 844)):
        for _ in range(3):  # Both website copies.
            page = browser.new_page(viewport={"width": width, "height": height})
            faults = []
            page.on("pageerror", lambda error: faults.append(str(error)[:120]))
            page.goto(SITE + "/", wait_until="load")
            page.wait_for_timeout(1500)
            footer = page.locator('footer a[href="/schools"]')
            expect(footer).to_have_text("Amaris for schools")
            wide = page.evaluate("document.documentElement.scrollWidth > innerWidth")
            if name == "phone":
                page.locator(".header-mobile-trigger").click()
            page.locator("summary:visible", has_text="Learn").click()
            link = page.locator('header a[href="/schools"]:visible')
            expect(link).to_have_count(1)
            expect(link).to_contain_text("Amaris for schools")
            link.click()
            page.wait_for_url("**/schools")
            expect(page.locator("h1")).to_contain_text("Follow your learners")
            print("LINKS", name, "ok", "wide", wide, faults)
            assert not wide and not faults
            page.close()
    browser.close()
