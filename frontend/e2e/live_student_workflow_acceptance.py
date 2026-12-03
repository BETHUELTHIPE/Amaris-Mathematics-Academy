"""AWS staging student dashboard browser acceptance using a dedicated TEST-ONLY account.

Never run with a staff account or a student's personal login. Credentials are
obtained solely from protected GitHub Actions secrets. Captured images mask
private student content; the script never prints credentials or invoice details.
"""

from __future__ import annotations

import os
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from playwright.sync_api import TimeoutError as BrowserTimeout
from playwright.sync_api import sync_playwright

PRIVATE_ROUTES = (
    "/dashboard",
    "/dashboard/orders",
    "/dashboard/notifications",
    "/dashboard/library",
    "/book-online-live-class",
    "/request-a-video",
)
OUT = Path("artifacts/live-student-dashboard")
VIEWPORTS = {
    "mobile": {"width": 390, "height": 844},
    "tablet": {"width": 834, "height": 1112},
    "desktop": {"width": 1440, "height": 900},
}


def require(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def main() -> None:
    staging_url = os.environ.get("AMARIS_BASE_URL", "").rstrip("/")
    require(staging_url == "https://16.171.164.5", "Expected the AWS staging HTTPS origin.")
    email = os.environ.get("STAGING_TEST_STUDENT_EMAIL", "").strip()
    password = os.environ.get("STAGING_TEST_STUDENT_PASSWORD", "")
    require(bool(email and password), "Dedicated verified test-student login secrets are not configured.")
    OUT.mkdir(parents=True, exist_ok=True)

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True)
        context = browser.new_context(
            viewport=VIEWPORTS["desktop"],
            locale="en-ZA",
            timezone_id="Africa/Johannesburg",
            reduced_motion="reduce",
        )
        page = context.new_page()
        page.set_default_timeout(20_000)
        try:
            health = page.request.get(staging_url + "/health/ready/", timeout=20_000)
            require(health.status == 200, "AWS staging health check failed.")
            for route in PRIVATE_ROUTES:
                page.goto(staging_url + route, wait_until="domcontentloaded")
                page.wait_for_url("**/login?*")
                url = urlsplit(page.url)
                require(
                    url.scheme == "https" and url.netloc == urlsplit(staging_url).netloc
                    and parse_qs(url.query).get("next") == [route],
                    "Signed-out destination was lost for " + route,
                )
                print("PASS signed-out protection for " + route, flush=True)

            response = page.goto(staging_url + "/login?next=%2Fdashboard", wait_until="domcontentloaded")
            require(response is not None and response.status < 400, "Student login page is unavailable.")
            password_input = page.locator('input[name="password"]')
            form = page.locator("form").filter(has=password_input)
            try:
                form.locator('input[name="email"]').fill(email)
                password_input.fill(password)
                form.get_by_role("button", name="Log in securely", exact=True).click()
                page.wait_for_url(staging_url + "/dashboard", timeout=35_000)
            except BrowserTimeout:
                raise AssertionError(
                    "The dedicated staging student did not reach the dashboard after password sign-in."
                ) from None
            page.get_by_role("heading", name="My learning workflows").wait_for(state="visible", timeout=20_000)

            for name, size in VIEWPORTS.items():
                page.set_viewport_size(size)
                page.get_by_role("heading", name="My learning workflows").wait_for(state="visible")
                nav = page.get_by_role("navigation", name="Dashboard navigation")
                require(nav.get_by_role("link", name="My workflows").is_visible(), "Workflow tab is hidden.")
                panel = page.locator("#my-workflows")
                require(panel.is_visible(), "Workflow panel is missing.")
                require(not panel.get_by_text("Workflow status is temporarily unavailable.").count(), "Authenticated student API unavailable.")
                metrics = page.evaluate("""() => ({
                    viewport: window.innerWidth,
                    content: Math.max(document.documentElement.scrollWidth, document.body.scrollWidth),
                })""")
                require(metrics["content"] <= metrics["viewport"] + 2, "Student page overflows horizontally.")

                # Screenshot ONLY this panel, never a full private student page.
                # Mask every student-specific card and progress line before
                # uploading the image to GitHub Actions evidence.
                panel.screenshot(
                    path=str(OUT / (name + "-redacted.png")),
                    mask=[
                        panel.locator("article"),
                        panel.locator('[role="progressbar"]').locator(".."),
                    ],
                )
                print("PASS AWS staging verified-student workflow UI: " + name, flush=True)

            page.get_by_role("button", name="Refresh my workflow progress").click()
            page.get_by_role("heading", name="My learning workflows").wait_for(state="visible")
            page.reload(wait_until="domcontentloaded")
            page.get_by_role("heading", name="My learning workflows").wait_for(state="visible")
            print("PASS AWS staging session persisted, workflow refresh functional", flush=True)

            for route in PRIVATE_ROUTES[1:]:
                reply = page.goto(staging_url + route, wait_until="domcontentloaded")
                require(
                    reply is not None and reply.status == 200 and page.url == staging_url + route,
                    "Private student route did not load: " + route,
                )
                main = page.locator("main")
                main.locator("h1").first.wait_for(state="visible")
                require(not main.get_by_text("temporarily unavailable", exact=False).count(), "Student data unavailable on " + route)
                print("PASS AWS staging authenticated screen " + route, flush=True)
        finally:
            context.close()
            browser.close()


if __name__ == "__main__":
    main()
