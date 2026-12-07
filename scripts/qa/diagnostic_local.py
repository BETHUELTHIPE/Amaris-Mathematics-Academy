import json
import re
from playwright.sync_api import sync_playwright

with sync_playwright() as p:
    browser = p.firefox.launch(headless=True)
    context = browser.new_context(viewport={"width": 390, "height": 844})
    page = context.new_page()
    errors = []
    def error(value):
        message = re.sub(r"https?://\\S+", "[url]", str(value).splitlines()[0])[:400]
        errors.append(message)
        print("DIAGNOSTIC_JS_ERROR=" + json.dumps({"message": message}), flush=True)
    page.on("pageerror", error)
    blocked = []
    def readonly(route):
        if route.request.method not in {"GET", "HEAD", "OPTIONS"}:
            from urllib.parse import urlsplit
            path = urlsplit(route.request.url).path
            blocked.append(path)
            print("DIAGNOSTIC_BLOCKED_POST=" + json.dumps({"path": path}), flush=True)
            route.abort()
        else:
            route.continue_()
    # Match the QA context's initial authenticated fixture navigation.
    page.goto("http://127.0.0.1:3000/dashboard", wait_until="load")
    context.add_cookies([{"name": "e2e-anonymous", "value": "true", "url": "http://127.0.0.1:3000"}])
    page.route("**/*", readonly)
    for path in ["/", "/courses", "/about", "/login", "/register", "/forgot-password", "/verify-email", "/dashboard"]:
        errors.clear()
        response = page.goto("http://127.0.0.1:3000" + path, wait_until="load", timeout=45000)
        page.wait_for_timeout(400)
        from urllib.parse import urlsplit
        print("DIAGNOSTIC_LOCAL=" + json.dumps({"path": path, "status": response.status,
              "resolved_path": urlsplit(page.url).path, "errors": errors,
              "overflow": page.evaluate("() => Math.max(document.documentElement.scrollWidth, document.body.scrollWidth) > innerWidth + 2")}), flush=True)
    context.close()
    browser.close()
