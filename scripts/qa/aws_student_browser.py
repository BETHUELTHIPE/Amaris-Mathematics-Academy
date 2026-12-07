import json
from urllib.parse import urlsplit
import os
from playwright.sync_api import sync_playwright

base = os.environ["AWS_STUDENT_BASE_URL"]
with sync_playwright() as p:
    browser = p.firefox.launch(headless=True)
    context = browser.new_context(viewport={"width": 390, "height": 844})
    context.route("**/*", lambda route: route.continue_() if route.request.method in {"GET", "HEAD", "OPTIONS"} else route.abort())
    page = context.new_page()
    home_h1 = None
    for path in ["/", "/login", "/courses", "/dashboard", "/documents"]:
        response = page.goto(base + path, wait_until="domcontentloaded", timeout=45000)
        page.wait_for_timeout(500)
        if path in {"/dashboard", "/documents"}:
            try:
                page.wait_for_url(lambda url: urlsplit(str(url)).path in {"/login", "/session-expired"}, timeout=8000)
            except Exception:
                pass
        current = urlsplit(page.url)
        heading = page.locator("h1").first.text_content() if page.locator("h1").count() else None
        row = {"path": path, "status": response.status, "resolved_origin": current.scheme + "://" + current.netloc,
               "resolved_path": current.path, "password_form": page.locator('input[type="password"]').count() > 0,
               "cache_control": response.headers.get("cache-control"), "same_heading_as_home": heading == home_h1}
        if path == "/":
            home_h1 = heading
        if path in {"/", "/login", "/courses"}:
            row.update(title=page.title(), public_heading=heading)
        print("DIAGNOSTIC_LIVE=" + json.dumps(row), flush=True)
    context.close()
    browser.close()
