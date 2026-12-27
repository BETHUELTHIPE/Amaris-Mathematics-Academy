"""TEMPORARY: opens staging's public pages as a visitor. Sends no form."""

import json
import os
import urllib.request

from playwright.sync_api import expect, sync_playwright

SITE = os.getenv("SITE", "https://16.171.164.5")
PAGES = ("/", "/courses", "/register", "/login", "/contact", "/book-online-class", "/announcements", "/schools", "/schools/register", "/privacy")

for query, place in (("baleni", "Eastern Cape"), ("false bay", "Western Cape"), ("king edward", "Gauteng")):
    with urllib.request.urlopen(f"{SITE}/api/schools?q={query.replace(' ', '%20')}", timeout=20) as reply:
        found = json.load(reply)
    assert any(place in row["place"] for row in found), query
    print("SEARCH", query, len(found))

with sync_playwright() as driver:
    browser = driver.chromium.launch(executable_path=os.getenv("CHROMIUM"), args=["--no-sandbox"])
    for width, height in ((390, 844), (1440, 900)):
        context = browser.new_context(viewport={"width": width, "height": height})
        page = context.new_page()
        faults = []
        page.on("pageerror", lambda error: faults.append(type(error).__name__ + " " + str(error)[:120]))
        for path in PAGES:
            faults.clear()
            reply = page.goto(SITE + path, wait_until="load", timeout=45_000)
            page.wait_for_timeout(1500)
            wide = page.evaluate("document.documentElement.scrollWidth > innerWidth")
            text = len(page.locator("body").inner_text())
            print("PAGE", width, path, reply.status, reply.headers.get("content-encoding"), "text", text, "wide", wide, faults)
            assert reply.status == 200 and text > 200 and not wide and not faults
        page.goto(SITE + "/register", wait_until="load")
        page.wait_for_timeout(1500)
        curriculum, level = page.locator('select[name="curriculum"]'), page.locator('select[name="academicLevel"]')
        levels = {}
        for value in curriculum.locator("option").evaluate_all("all => all.map(o => o.value).filter(Boolean)"):
            curriculum.select_option(value)
            page.wait_for_timeout(100)
            levels[value] = level.locator("option").evaluate_all("all => all.map(o => o.value).filter(Boolean)") if level.count() else "typed"
        print("LEVELS", json.dumps(levels))
        assert levels["caps"] == levels["ieb"] == [f"Grade {n}" for n in range(8, 13)]
        assert levels["ncv"] == [f"NCV Level {n}" for n in range(2, 5)] and {"university", "adult"} <= set(levels)
        school = page.locator('[name="institution"]')
        school.press_sequentially("baleni high", delay=40)
        option = page.locator("[role=option]").first
        expect(option).to_contain_text("Eastern Cape", timeout=10_000)
        option.click()
        expect(page.locator('[name="schoolCode"]')).not_to_have_value("")
        print("SCHOOL_PICKED", width)
        context.close()
    browser.close()

# The school's own pages ask a visitor to sign in.
with sync_playwright() as driver:
    browser = driver.chromium.launch(args=["--no-sandbox"])
    page = browser.new_page()
    for path in ("/school", "/school/people"):
        page.goto(SITE + path, wait_until="load")
        print("PRIVATE", path, "/login" in page.url)
        assert "/login" in page.url
    page.goto(SITE + "/join-school/ABCDEFGH", wait_until="load")
    expect(page.get_by_role("heading", name="Join your school on Amaris")).to_be_visible()
    print("JOIN_PAGE True")
    browser.close()
