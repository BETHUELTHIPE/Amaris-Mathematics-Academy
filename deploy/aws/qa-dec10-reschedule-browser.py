import json
import os
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

site = "https://localhost:3443"
state = json.loads(Path(os.environ["QA_RESCHEDULE_FIXTURE"]).read_text())
booking = state["booking"]
confirmation = f"{site}/book-online-live-class/confirmation?reference={booking}"
reschedule = f"{site}/book-online-live-class/reschedule?reference={booking}"
action = f"{site}/api/reschedule/{booking}"


def sign_in(page, role):
    page.goto(site + "/login?next=%2Fdashboard")
    form = page.locator('form:has(input[name="password"])')
    form.locator('input[name="email"]').fill(state["actors"][role]["email"])
    form.locator('input[name="password"]').fill(state["actors"][role]["password"])
    form.get_by_role("button", name="Log in securely").click()
    page.wait_for_url(site + "/dashboard", timeout=35000)


with sync_playwright() as playwright:
    browser = playwright.chromium.launch()
    owner = browser.new_context(ignore_https_errors=True, viewport={"width": 320, "height": 800})
    page = owner.new_page()
    sign_in(page, "owner")
    page.goto(confirmation)
    expect(page.get_by_role("link", name="Open Zoom class")).to_have_attribute("href", state["zoom"])
    page.get_by_role("link", name="Request a new class time").click()
    page.wait_for_url(reschedule)
    expect(page.get_by_role("heading", name="Request a new class time")).to_be_visible()
    expect(page.get_by_role("radio")).to_have_count(1)
    assert page.evaluate("document.documentElement.scrollWidth === window.innerWidth"), "320px reschedule page overflows"
    foreign = page.request.post(action, form={
        "intent":"request", "previous_slot_id":state["slot"], "slot_id":state["proposed"],
    }, headers={"Origin":"https://unrelated.example.test"}, max_redirects=0)
    assert foreign.status == 403, f"Foreign Origin HTTP {foreign.status}"
    page.get_by_role("radio").check()
    with page.expect_response(lambda response: response.url == action and response.request.method == "POST") as submitted:
        page.get_by_role("button", name="Submit reschedule request").click()
    assert submitted.value.status == 303, f"Canonical submit HTTP {submitted.value.status}"
    assert submitted.value.headers.get("location") == reschedule, "Canonical submit result or redirect mismatched"
    page.wait_for_url(reschedule)
    expect(page.get_by_role("region", name="Request status").get_by_role("status")).to_contain_text("Pending Zoom and calendar verification")
    expect(page.get_by_text("Your class has not moved.", exact=False)).to_be_visible()
    assert page.evaluate("document.documentElement.scrollWidth === window.innerWidth"), "320px pending page overflows"
    print("PASS: canonical HTTPS owner submitted a pending request from the real booking page at 320px; foreign Origin denied.")
    outsider = browser.new_context(ignore_https_errors=True).new_page()
    sign_in(outsider, "other")
    outsider.goto(reschedule)
    expect(outsider.get_by_text("This booking is unavailable from your account.", exact=True)).to_be_visible()
    expect(outsider.get_by_role("button", name="Cancel this request")).to_have_count(0)
    print("PASS: another signed-in student cannot see or cancel the owner's request.")
    with page.expect_response(lambda response: response.url == action and response.request.method == "POST") as cancelled:
        page.get_by_role("button", name="Cancel this request").click()
    assert cancelled.value.status == 303, f"Canonical cancel HTTP {cancelled.value.status}"
    assert cancelled.value.headers.get("location") == reschedule, "Canonical cancel result or redirect mismatched"
    page.wait_for_url(reschedule)
    expect(page.get_by_role("button", name="Submit reschedule request")).to_be_visible()
    page.get_by_role("link", name="Back to current booking").click()
    page.wait_for_url(confirmation)
    expect(page.get_by_role("link", name="Open Zoom class")).to_have_attribute("href", state["zoom"])
    expect(page.get_by_text(state["invoice"], exact=True)).to_be_visible()
    print("PASS: owner cancelled from the browser; original Zoom link and invoice remain visible.")
    browser.close()
