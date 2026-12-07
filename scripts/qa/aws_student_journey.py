"""Synthetic-student staging journey; credentials and private pages are never recorded."""
import json
import os
from pathlib import Path
import re
import time
from urllib.parse import urlsplit, urlunsplit, parse_qs, urlencode
from playwright.sync_api import sync_playwright

BASE = os.environ["AWS_STUDENT_BASE_URL"].rstrip("/")
WIDTHS = (320, 390, 768, 1024, 1440)
ROWS = []

def record(check, status, **extra):
    row = {"check": check, "status": status, **extra}
    ROWS.append(row)
    print("AMARIS_STUDENT_CHECK=" + json.dumps(row), flush=True)

def require(value, message):
    if not value:
        raise AssertionError(message)

def same_origin(url):
    target, base = urlsplit(url), urlsplit(BASE)
    return (target.scheme, target.netloc) == (base.scheme, base.netloc)

def visit(page, path):
    started = time.monotonic()
    response = page.goto(BASE + path, wait_until="domcontentloaded", timeout=45000)
    require(response is not None and response.status < 400, "Student page did not return a successful response.")
    require(same_origin(page.url), "Student page left the verified staging origin.")
    return round((time.monotonic() - started) * 1000)

def layouts(page, path, name):
    for width in WIDTHS:
        page.set_viewport_size({"width": width, "height": 900})
        elapsed = visit(page, path)
        require(urlsplit(page.url).path not in {"/login", "/session-expired"}, "Student session was lost.")
        page.wait_for_timeout(200)
        metrics = page.evaluate("""() => ({
            viewport: innerWidth, document: document.documentElement.scrollWidth,
            body: document.body.scrollWidth, h1: document.querySelectorAll('h1').length
        })""")
        require(metrics["h1"] == 1, "Student page has an invalid primary heading.")
        require(max(metrics["document"], metrics["body"]) <= width + 2, "Student page overflows horizontally.")
        record(name, "PASS", width=width, route=urlsplit(page.url).path, navigation_ms=elapsed)

def main():
    email = os.environ.get("STAGING_STUDENT_EMAIL")
    password = os.environ.get("STAGING_STUDENT_PASSWORD")
    require(email and password, "Dedicated synthetic staging student secrets are unavailable.")
    require(os.environ.get("AWS_DISCOVERY_CONFIRMED") == "true", "AWS staging discovery is required.")
    require(BASE.startswith("https://") or (
        BASE == "http://127.0.0.1:4310" and os.environ.get("QA_TRANSPORT") == "ssm"
    ), "Student credentials require HTTPS or the verified existing-node SSM tunnel.")
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True)
        context = browser.new_context(viewport={"width": 390, "height": 844},
                                      locale="en-ZA", timezone_id="Africa/Johannesburg")
        # Only login, logout and lesson progress may issue browser writes.
        # External payment, contact, verification and booking submissions are blocked.
        def guard(route):
            request = route.request
            path = urlsplit(request.url).path
            allowed = request.method in {"GET", "HEAD", "OPTIONS"} or (
                request.method == "POST" and same_origin(request.url) and
                (path in {"/login", "/auth/logout", "/logout", "/dashboard"} or path.startswith("/learn/"))
            )
            route.continue_() if allowed else route.abort()
        context.route("**/*", guard)
        page = context.new_page()
        page.set_default_timeout(15000)
        try:
            visit(page, "/login")
            require(urlsplit(page.url).path == "/login", "Fresh browser unexpectedly has an authenticated session.")
            page.get_by_role("heading", name="Welcome back.", exact=True).wait_for(state="visible")
            page.locator('input[name="email"]').fill(email)
            page.locator('input[name="password"]').fill(password)
            page.get_by_role("button", name="Log in securely", exact=True).click()
            page.wait_for_url(lambda url: urlsplit(str(url)).path == "/dashboard", timeout=45000)
            record("synthetic-password-login", "PASS")
            for path, name in [("/dashboard", "dashboard-layout"), ("/documents", "documents-layout"),
                               ("/documents/invoice", "invoice-layout"), ("/documents/letterhead", "letterhead-layout")]:
                layouts(page, path, name)
            visit(page, "/dashboard")
            lessons = page.locator('main a[href^="/learn/"]')
            if lessons.count() == 0:
                record("enrolled-lesson-progress", "BLOCKED", reason="Synthetic student has no linked enrolled lesson.")
            else:
                href = lessons.first.get_attribute("href")
                parsed = urlsplit(href)
                require(not parsed.netloc and parsed.path.startswith("/learn/"), "Unexpected lesson destination.")
                layouts(page, href, "protected-lesson-layout")
                original = int(parse_qs(parsed.query).get("t", ["0"])[0])
                target = min(86400, max(0, original) + 1)
                probe = urlunsplit(("", "", parsed.path, urlencode({"t": target}), ""))
                visit(page, probe)
                page.get_by_role("button", name="Save progress", exact=True).click()
                page.wait_for_url(lambda url: urlsplit(str(url)).path == "/dashboard", timeout=45000)
                page.reload(wait_until="domcontentloaded")
                links = page.locator('main a[href^="' + parsed.path + '"]')
                require(links.count() > 0, "Saved lesson is missing from the dashboard after reload.")
                saved = parse_qs(urlsplit(links.first.get_attribute("href")).query).get("t", [None])[0]
                require(saved == str(target), "Saved lesson position did not persist after reload.")
                record("save-progress-and-resume-after-reload", "PASS", saved_position_seconds=target)
            # Inspect one checkout only. Never submit the gateway form.
            visit(page, "/checkout/caps-grade-12-mathematics")
            form = page.locator('form[action^="https://sandbox.payfast.co.za/"]')
            if form.count():
                gateway = urlsplit(form.first.get_attribute("action"))
                require(gateway.hostname == "sandbox.payfast.co.za", "Unexpected sandbox gateway.")
                record("sandbox-checkout-form", "PASS", gateway_host=gateway.hostname)
                for width in WIDTHS:
                    page.set_viewport_size({"width": width, "height": 900})
                    metrics = page.evaluate("() => Math.max(document.documentElement.scrollWidth, document.body.scrollWidth)")
                    require(metrics <= width + 2, "Sandbox checkout overflows horizontally.")
                    record("sandbox-checkout-layout", "PASS", width=width)
            else:
                record("sandbox-checkout-form", "BLOCKED", reason="A sandbox-only gateway was not verified; no payment was submitted.")
            visit(page, "/dashboard")
            signout = page.get_by_role("button", name=re.compile("sign out|log out", re.I))
            if signout.count():
                signout.first.click()
                page.wait_for_load_state("domcontentloaded")
                visit(page, "/dashboard")
                require(urlsplit(page.url).path in {"/login", "/session-expired"}, "Sign out did not revoke protected browser access.")
                record("signout-and-protected-access", "PASS")
            else:
                record("signout-and-protected-access", "BLOCKED", reason="No sign-out control was found.")
        except Exception as error:
            # Never print Playwright exception text, DOM, credentials, cookies or tokens.
            record("student-journey", "FAIL", error_type=type(error).__name__,
                   reason=str(error) if isinstance(error, AssertionError) else "Browser interaction failed; no private browser details recorded.")
        finally:
            context.close()
            browser.close()
    return finish()

def finish():
    output = Path("artifacts/aws-student/journey.json")
    output.parent.mkdir(parents=True, exist_ok=True)
    report = {"checks": ROWS, "transport": os.environ.get("QA_TRANSPORT"),
              "scope": "Dedicated synthetic student only; no screenshots, storage state or credential values retained.",
              "not_run": ["New account/email verification", "External PayFast submission/settlement",
                          "Confirmed booking/Zoom/notification delivery", "Public TLS/cookie and field INP verification"],
              "timing_note": "Navigation times through SSM are diagnostic and do not establish public-site performance."}
    output.write_text(json.dumps(report, indent=2) + "\n")
    return 1 if any(row["status"] != "PASS" for row in ROWS) else 0

if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as error:
        record("student-setup", "BLOCKED", error_type=type(error).__name__,
               reason=str(error) if isinstance(error, AssertionError) else "Setup could not complete.")
        finish()
        raise SystemExit(2)
