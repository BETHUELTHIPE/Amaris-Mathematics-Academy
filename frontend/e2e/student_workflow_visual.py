"""Browser acceptance of the authenticated synthetic workflow dashboard.

Runs only against a local development build with compile-time synthetic test
identity and fake student-scoped data. Never logs in to a production account or
attempts PayFast payments. The screenshots are intentionally fictitious.
"""

from __future__ import annotations

import os
import re
from pathlib import Path

from playwright.sync_api import sync_playwright

BASE = os.environ.get("E2E_BASE_URL", "http://127.0.0.1:3000").rstrip("/")
OUT = Path(os.environ.get("E2E_VISUAL_ARTIFACT_DIR", "artifacts/student-workflows"))
OUT.mkdir(parents=True, exist_ok=True)
AXE = Path("node_modules/axe-core/axe.min.js")

SIZES = {
    "narrow-mobile": {"width": 320, "height": 700},
    "mobile": {"width": 390, "height": 844},
    "tablet": {"width": 834, "height": 1112},
    "desktop": {"width": 1440, "height": 1000},
}


def check(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def run() -> None:
    check(AXE.is_file(), "Missing axe-core bundle: install frontend dependencies")
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True)
        try:
            for name, viewport in SIZES.items():
                context = browser.new_context(
                    viewport=viewport,
                    locale="en-ZA",
                    has_touch=name == "narrow-mobile",
                    timezone_id="Africa/Johannesburg",
                    reduced_motion="reduce",
                )
                page = context.new_page()
                page.set_default_timeout(15_000)
                try:
                    response = page.goto(BASE + "/dashboard", wait_until="domcontentloaded", timeout=30_000)
                    check(response is not None and response.status == 200, "Dashboard did not return HTTP 200")
                    page.get_by_role("heading", name="My learning workflows").wait_for(state="visible")
                    check(page.get_by_role("heading", name="Welcome, Responsive.").is_visible(), "Synthetic verified student was not authenticated")
                    banner = page.locator('section[aria-labelledby="student-dashboard-title"]')
                    contact = banner.get_by_role("region", name="Your contact details")
                    check(contact.count() == 1, "Contact details must be in the welcome header")
                    check(contact.locator("dt").all_text_contents() == ["Full name", "Email address", "Cell phone number"], "Expected all three contact labels")
                    check(contact.locator("dd").all_text_contents() == ["Responsive Student", "responsive.student@example.test", "+12025550142"], "Expected the signed-in student's exact contact details")
                    contact_box = contact.bounding_box()
                    check(contact_box is not None and contact_box["y"] + contact_box["height"] <= viewport["height"], "All contact details must be visible without scrolling")
                    check(page.get_by_role("region", name="Your contact details").count() == 1, "Contact details must not be duplicated")
                    check(page.locator("#my-workflows article").count() == 4, "Expected four synthetic student-owned workflows")
                    nav = page.get_by_role("navigation", name="Dashboard navigation")
                    link = nav.get_by_role("link", name="My workflows")
                    check(link.is_visible(), "Student workflow navigation is not visible")
                    check(link.get_attribute("href") == "/dashboard#my-workflows", "Workflow navigation target is wrong")

                    course = page.locator("#my-workflows article").filter(has_text="CAPS Grade 12 Mathematics — synthetic visual test")
                    live = page.locator("#my-workflows article").filter(has_text="Zoom Algebra Class — synthetic visual test")
                    review = page.locator("#my-workflows article").filter(has_text="Trigonometry video — synthetic visual test")
                    ready = page.locator("#my-workflows article").filter(has_text="Functions video — synthetic visual test")
                    for card in (course, live, review, ready):
                        check(card.count() == 1 and card.is_visible(), "One student workflow card is missing")

                    check("3 of 3 stages confirmed" in course.inner_text(), "Paid course access not correctly verified")
                    check("3 of 4 stages confirmed" in live.inner_text(), "Confirmed class falsely appears completed")
                    check("5 of 7 stages confirmed" in review.inner_text(), "Video under review falsely appears ready")
                    check("7 of 7 stages confirmed" in ready.inner_text(), "Completed video not shown as ready")
                    check(page.get_by_role("progressbar", name="CAPS Grade 12 Mathematics — synthetic visual test learning progress").get_attribute("aria-valuenow") == "63", "Course progress must come from synthetic record")
                    check(not page.get_by_text("temporarily unavailable").count(), "Synthetic workflow service falsely reported unavailable")

                    metrics = page.evaluate("""() => ({
                      viewport: window.innerWidth,
                      widest: Math.max(document.documentElement.scrollWidth, document.body.scrollWidth),
                    })""")
                    check(metrics["widest"] <= metrics["viewport"] + 2, "Dashboard horizontally overflows at " + name)

                    page.add_script_tag(path=str(AXE))
                    report = page.evaluate("""async () => {
                      const sections = {include: ['#my-workflows', 'section[aria-labelledby="student-dashboard-title"]']};
                      return axe.run(sections, {
                        runOnly: {type: 'tag', values: ['wcag2a','wcag2aa','wcag21aa','wcag22aa']},
                        resultTypes: ['violations'],
                      });
                    }""")
                    violations = report.get("violations", [])
                    check(not violations, "Workflow WCAG violations: " + ", ".join(v.get("id", "?") for v in violations))

                    page.screenshot(path=str(OUT / (name + "-student-workflows.png")), full_page=True)

                    refresh = page.get_by_role("button", name="Refresh my workflow progress")
                    refresh.click()
                    page.get_by_role("heading", name="My learning workflows").wait_for(state="visible")
                    check(page.locator("#my-workflows article").count() == 4, "Refreshing lost workflow cards")
                    video = banner.get_by_role("link", name="Request a topic video", exact=True)
                    check(video.count() == 1 and video.is_visible(), "Expected one topic video request action in the workspace header")
                    video_box = video.bounding_box()
                    check(video_box is not None and video_box["height"] >= 44, "Topic video request needs a usable tap target")
                    check(video.get_attribute("href") == "/request-a-video", "Topic video request must open the existing request page")
                    booking = page.get_by_role("link", name="Book an online class", exact=True)
                    check(booking.count() == 1, "Expected one dashboard booking action")
                    box = booking.bounding_box()
                    check(box is not None and box["height"] >= 44 and box["y"] + box["height"] <= viewport["height"], "Booking action must be immediately visible with a usable tap target")
                    check(booking.get_attribute("href") == "/book-online-live-class", "Booking action must use the canonical booking route")
                    if name == "narrow-mobile":
                        booking.tap()
                    else:
                        booking.focus()
                        booking.press("Enter")
                    page.wait_for_url(re.compile(r"/book-online-live-class/?$"))
                    page.get_by_role("heading", name="Choose your programme, topic and tutor time.").wait_for(state="visible")
                    page.get_by_role("combobox", name="Programme", exact=True).wait_for(state="visible")
                    print("PASS " + name + " student contact header and authenticated booking navigation, workflow states, accessibility, refresh", flush=True)
                except Exception:
                    page.screenshot(path=str(OUT / (name + "-failure.png")), full_page=True)
                    raise
                finally:
                    context.close()
        finally:
            browser.close()


if __name__ == "__main__":
    run()
