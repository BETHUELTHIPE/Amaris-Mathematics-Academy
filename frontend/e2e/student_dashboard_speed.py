"""Exercise all dashboard pages with isolated, deliberately slow student reads.

The browser serves the built ECS app, uses two synthetic authenticated sessions,
and never connects to external services. Results are controlled lab timings,
not real-user measurements. An optional matching baseline uses the same fixture.
"""

import base64
import hashlib
import hmac
import json
import os
import statistics
import threading
import time
from collections import Counter
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from playwright.sync_api import expect, sync_playwright

AUTH_PORT = int(os.getenv("DASHBOARD_AUTH_PORT", "8899"))
API_PORT = int(os.getenv("DASHBOARD_API_PORT", "8000"))
AUTH_ORIGIN = f"http://127.0.0.1:{AUTH_PORT}"
CURRENT = os.getenv("DASHBOARD_CURRENT", "http://127.0.0.1:3000")
BASELINE = os.getenv("DASHBOARD_BASELINE", "")
ARTIFACTS = Path(os.getenv("DASHBOARD_ARTIFACTS", "artifacts/dashboard-speed"))
WAIT = float(os.getenv("DASHBOARD_FIXTURE_DELAY", "0.65"))
COUNT_LOCK = threading.Lock()
COUNT = Counter()
ROUTES = [
    ("/dashboard", "Welcome, Riley.", "Fixture Applied Mathematics"),
    ("/dashboard/orders", "Orders & payments", "Fixture order 01"),
    ("/dashboard/notifications", "Notifications", "Fixture notification 01"),
    ("/dashboard/library", "Library", "Fixture Revision Worksheet"),
]
ACCOUNT = ("/dashboard/account", "Profile & security", "Email verified")
ALL_ROUTES = [*ROUTES, ACCOUNT]
DEVICE_SIZES = [(320, 720), (390, 844), (834, 1112), (1440, 1000)]
OBSERVERS = """(() => {
 const out = window.__dashMetrics = { lcp: 0, cls: 0 };
 try {
   new PerformanceObserver(list => {
     for (const item of list.getEntries()) out.lcp = item.startTime;
   }).observe({ type: "largest-contentful-paint", buffered: true });
   new PerformanceObserver(list => {
     for (const item of list.getEntries()) if (!item.hadRecentInput) out.cls += item.value;
   }).observe({ type: "layout-shift", buffered: true });
 } catch {}
})();"""


def b64(data):
    return base64.urlsafe_b64encode(data).decode().rstrip("=")


def student_sessions():
    for i, (label, first) in enumerate((("owner", "Riley"), ("other", "Casey"), ("unverified", "Unverified")), 1):
        email = f"{label}@example.test"
        uid = f"00000000-0000-4000-8000-00000000010{i}"
        meta = {"first_name": first, "last_name": "de la Cruz Fixture" if label == "owner" else "Fixture"}
        meta |= {"mobile": f"+27 71 000 000{i}", "country": "ZA", "province": "Gauteng", "city": "Pretoria",
                 "institution": "Fixture School", "curriculum": "caps", "academic_level": "Grade 12",
                 "is_adult": False, "parent_name": "Fixture Parent", "parent_email": "parent@example.test",
                 "terms_accepted_at": "2026-12-01T00:00:00Z"}
        # Simulate token metadata that predates a contact change.
        jwt_meta = {"first_name": first, "last_name": "Outdated", "mobile": "+27 71 000 0009"}
        user = {
            "id": uid, "email": email, "aud": "authenticated", "role": "authenticated",
            "email_confirmed_at": None if label == "unverified" else "2026-12-01T00:00:00Z",
            "created_at": "2026-12-01T00:00:00Z",
            "app_metadata": {"provider": "email"}, "user_metadata": meta, "identities": [],
        }
        now = int(time.time())
        fields = [
            {"alg": "HS256", "typ": "JWT"},
            {"sub": uid, "iat": now, "exp": now + 3600, "aud": "authenticated", "iss": AUTH_ORIGIN + "/auth/v1",
             "email": f"stale-{email}", "user_metadata": jwt_meta, "role": "authenticated"},
        ]
        body = ".".join(b64(json.dumps(part).encode()) for part in fields)
        signed = body + "." + b64(hmac.new(b"dashboard-local-fixture-only", body.encode(), hashlib.sha256).digest())
        yield label, {"access_token": signed, "refresh_token": "local-test-token",
                      "expires_at": now + 3600, "expires_in": 3600, "token_type": "bearer", "user": user}


SESSIONS = dict(student_sessions())
DATE = "2026-12-08T10:00:00+02:00"


class FixtureServer(BaseHTTPRequestHandler):
    def log_message(self, *_args):
        pass

    def respond(self, value, status=200):
        body = json.dumps(value).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        headers = self.headers
        path = urlsplit(self.path).path
        who = next((key for key, session in SESSIONS.items()
                    if headers.get("Authorization") == "Bearer " + session["access_token"]), "")
        if path.startswith("/student/"):
            with COUNT_LOCK:
                COUNT["student-api"] += 1
            if not who:
                return self.respond({}, 401)
            time.sleep(WAIT)
        if path == "/auth/v1/user":
            if not who:
                return self.respond({}, 401)
            with COUNT_LOCK:
                COUNT[f"auth-{who}"] += 1
            time.sleep(0.07)
            return self.respond(SESSIONS[who]["user"])
        root = path.removeprefix("/api/v1")
        if root.startswith("/student/"):
            if not path.startswith("/student/"):
                with COUNT_LOCK:
                    COUNT["student-api"] += 1
                if not who:
                    return self.respond({}, 401)
                time.sleep(WAIT)
            return self.private(root, who)
        if root == "/health/ready":
            return self.respond({"status": "ready"})
        return self.respond({}, 404)

    def do_PUT(self):
        """Supabase's own update call: merge the submitted details into the signed-in account."""
        session = next((item for item in SESSIONS.values()
                        if self.headers.get("Authorization") == "Bearer " + item["access_token"]), None)
        if urlsplit(self.path).path != "/auth/v1/user" or session is None:
            return self.respond({}, 401)
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        session["user"]["user_metadata"].update(body["data"])
        return self.respond(session["user"])

    def private(self, path, who):
        if path == "/student/courses/":
            title = "Fixture Applied Mathematics" if who == "owner" else "Second student's own course"
            return self.respond([{
                "course": {"slug": "fixture-course", "title": title, "first_lesson_slug": "first-lesson"},
                "resume": {"course_slug": "fixture-course", "enrollment_status": "active",
                           "progress_percent": 0, "last_position_seconds": 0, "last_lesson": None,
                           "progress_updated_at": None},
            }])
        if path == "/student/orders/":
            prefix = "Fixture order" if who == "owner" else "Second student order"
            return self.respond([{
                "kind": "course", "reference": f"PF-QA-{who}-{i:02}", "title": f"{prefix} {i:02}",
                "detail": "Course enrolment", "amount": "950.00", "currency": "ZAR", "status": "paid",
                "status_label": "Paid", "created_at": DATE, "paid_at": DATE, "invoice_number": "",
                "invoice_ready": False, "href": "/courses/fixture-course",
            } for i in range(1, 13)])
        if path == "/student/notifications/":
            return self.respond([{
                "id": f"fixture-{who}-{i:02}", "category": "payment",
                "title": f"Fixture notification {i:02}", "message": "Payment confirmation for your course.",
                "delivery_status": "Sent", "occurred_at": DATE, "href": "/dashboard/orders",
            } for i in range(1, 13)])
        if path == "/student/library/":
            query = parse_qs(urlsplit(self.path).query)
            results = [] if "q" in query and "revision" not in query["q"][0].lower() else [{
                "id": "00000000-0000-4000-8000-000000000176", "title": "Fixture Revision Worksheet",
                "description": "Practice with algebra and trigonometry.", "resource_type": "worksheet",
                "subject": "Mathematics", "level": "Grade 12",
                "original_name": "caps-grade-12-quadratic-expressions-practice-worksheet.pdf",
                "size_bytes": 90000, "content_type": "application/pdf", "is_published": True,
                "created_at": DATE, "can_manage": False,
            }]
            return self.respond({"results": results, "count": len(results), "page": 1, "page_size": 12})
        if path == "/student/subscriptions/":
            return self.respond([{
                "reference": "SUB-" + "1" * 32, "curriculum": "caps", "curriculum_label": "Fixture CAPS programme",
                "months": 4, "amount": "3800.00", "currency": "ZAR", "status": "paid",
                "gateway_mode": "sandbox", "starts_at": DATE, "ends_at": "2027-04-08T10:00:00+02:00",
                "checkout_expires_at": DATE, "active": True,
            }])
        if path == "/student/curriculum/":
            return self.respond({"curriculum": "caps", "academic_level": "Grade 12"})
        if path == "/student/video-requests/":
            return self.respond([])
        return self.respond({}, 404)


def start_fixtures():
    for port in (AUTH_PORT, API_PORT):
        server = ThreadingHTTPServer(("127.0.0.1", port), FixtureServer)
        threading.Thread(target=server.serve_forever, daemon=True).start()


def signed_context(browser, origin, width, height, who="owner", reduced="no-preference", signed=True):
    ctx = browser.new_context(viewport={"width": width, "height": height}, reduced_motion=reduced)
    ctx.route("**/*", lambda r: r.continue_() if urlsplit(r.request.url).hostname == "127.0.0.1" else r.abort())
    if signed:
        ctx.add_cookies([{
            "name": "sb-127-auth-token", "value": "base64-" + b64(json.dumps(SESSIONS[who]).encode()),
            "url": origin + "/", "httpOnly": True, "sameSite": "Lax",
        }])
    ctx.add_init_script(OBSERVERS)
    return ctx


def layout_fits(page):
    bounds = page.evaluate("({ width: innerWidth, content: document.documentElement.scrollWidth })")
    assert bounds["content"] <= bounds["width"] + 2, (page.url, bounds)


def initial_view(page, origin, route, heading, content):
    response = page.goto(origin + route, wait_until="commit", timeout=25000)
    assert response and response.status < 400
    expect(page.get_by_role("heading", name=heading, exact=True)).to_be_visible(timeout=18000)
    shell = page.evaluate("performance.now()")
    expect(page.get_by_text(content, exact=False).first).to_be_visible(timeout=18000)
    settled = page.evaluate("performance.now()")
    layout_fits(page)
    return shell, settled


def measure(browser, origin, route, heading, content):
    context = signed_context(browser, origin, 390, 844)
    try:
        page = context.new_page()
        cdp = context.new_cdp_session(page)
        cdp.send("Network.enable")
        cdp.send("Network.setCacheDisabled", {"cacheDisabled": True})
        cdp.send("Network.emulateNetworkConditions", {
            "offline": False, "latency": 120, "downloadThroughput": 200_000, "uploadThroughput": 90_000,
            "connectionType": "cellular4g",
        })
        cdp.send("Emulation.setCPUThrottlingRate", {"rate": 4})
        with COUNT_LOCK:
            before = COUNT["auth-owner"]
        shell, settled = initial_view(page, origin, route, heading, content)
        page.wait_for_timeout(450)
        browser_metrics = page.evaluate("window.__dashMetrics")
        with COUNT_LOCK:
            auth_calls = COUNT["auth-owner"] - before
        return {"shell_ms": round(shell, 1), "content_ms": round(settled, 1),
                "lcp_ms": round(browser_metrics["lcp"], 1), "cls": round(browser_metrics["cls"], 4),
                "auth_user_calls": auth_calls}
    finally:
        context.close()


def screenshot_layout(browser, origin):
    for width, height in DEVICE_SIZES:
        ctx = signed_context(browser, origin, width, height)
        try:
            page = ctx.new_page()
            for route, heading, content in ALL_ROUTES:
                initial_view(page, origin, route, heading, content)
                animation = page.locator("[data-dashboard-decor]").evaluate("(node) => getComputedStyle(node).animationName")
                assert animation != "none", f"Missing standard decorative animation on {route}"
                if width in (390, 1440):
                    filename = route.replace("/", "-").strip("-") + f"-{width}.png"
                    page.screenshot(path=str(ARTIFACTS / filename), animations="disabled")
        finally:
            ctx.close()
    for route, heading, content in ALL_ROUTES:
        ctx = signed_context(browser, origin, 320, 720, reduced="reduce")
        try:
            page = ctx.new_page()
            initial_view(page, origin, route, heading, content)
            decor = page.locator("[data-dashboard-decor]")
            assert decor.evaluate("(node) => getComputedStyle(node).animationName") == "none"
            page.keyboard.press("Tab")
            expect(page.get_by_role("link", name="Skip to dashboard content")).to_be_focused()
            expect(page.get_by_role("link", name="Amaris Mathematics Academy home")).to_be_visible()
            expect(page.get_by_role("button", name="Sign out", exact=True)).to_be_visible()
        finally:
            ctx.close()


def privacy_and_controls(browser, origin):
    unknown = signed_context(browser, origin, 390, 844, signed=False)
    for route, _, _ in ALL_ROUTES:
        page = unknown.new_page()
        page.goto(origin + route, wait_until="domcontentloaded")
        page.wait_for_url("**/login?next=**", timeout=18000)
        page.close()
    unknown.close()

    other = signed_context(browser, origin, 390, 844, who="other")
    page = other.new_page()
    initial_view(page, origin, "/dashboard", "Welcome, Casey.", "Second student's own course")
    assert page.get_by_text("Fixture Applied Mathematics", exact=True).count() == 0
    other.close()

    owner = signed_context(browser, origin, 320, 720)
    page = owner.new_page()
    initial_view(page, origin, "/dashboard/library", "Library", "Fixture Revision Worksheet")
    page.get_by_role("searchbox").fill("unmatched")
    page.get_by_role("button", name="Search", exact=True).click()
    expect(page.get_by_role("heading", name="No documents found")).to_be_visible()
    layout_fits(page)
    owner.close()



def contact_details(browser, origin):
    routes = ("/dashboard", "/dashboard/account")
    owner_values = ("Riley de la Cruz Fixture", "owner@example.test", "+27 71 000 0001")
    for width, height in ((320, 720), (1440, 1000)):
        owner = signed_context(browser, origin, width, height)
        page = owner.new_page()
        for route in routes:
            response = page.goto(origin + route)
            assert response and response.ok
            cache_control = response.headers.get("cache-control", "").lower()
            assert "private" in cache_control and "no-store" in cache_control, cache_control
            section = page.get_by_role("region", name="Your details")
            for value in ("Full name", "Email address", "Cell phone number", *owner_values):
                expect(section.get_by_text(value, exact=True)).to_be_visible()
            expect(section).not_to_contain_text("Outdated")
            expect(section).not_to_contain_text("+27 71 000 0009")
            expect(section).not_to_contain_text("stale-owner@example.test")
            layout_fits(page)
        owner.close()

    for who in ("other", "unverified", "anonymous"):
        context = signed_context(browser, origin, 320, 720, who=who, signed=who != "anonymous")
        page = context.new_page()
        for route in routes:
            page.goto(origin + route)
            if who == "other":
                section = page.get_by_role("region", name="Your details")
                for value in ("Casey Fixture", "other@example.test", "+27 71 000 0002"):
                    expect(section.get_by_text(value, exact=True)).to_be_visible()
            else:
                page.wait_for_url("**/verify-email?email=**" if who == "unverified" else "**/login?next=**")
                expect(page.get_by_role("region", name="Your details")).to_have_count(0)
                assert "+27 71 000 0003" not in page.content()
            assert not any(value in page.content() for value in owner_values)
        context.close()


def main():
    ARTIFACTS.mkdir(parents=True, exist_ok=True)
    start_fixtures()
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=os.getenv("CHROME") or None, args=["--no-sandbox"])
        reports = {}
        for label, origin in [("baseline", BASELINE), ("candidate", CURRENT)]:
            if not origin:
                continue
            reports[label] = {
                route: [measure(browser, origin, route, heading, content) for _ in range(3)]
                for route, heading, content in (ROUTES if label == "baseline" else ALL_ROUTES)
            }
        for label, report in reports.items():
            for route, samples in report.items():
                medians = {key: statistics.median(sample[key] for sample in samples) for key in samples[0]}
                print(label, route, json.dumps(medians), flush=True)
        (ARTIFACTS / "timings.json").write_text(json.dumps(reports, indent=2) + "\n")
        screenshot_layout(browser, CURRENT)
        privacy_and_controls(browser, CURRENT)
        contact_details(browser, CURRENT)
        browser.close()
        print("PASS: all five private pages fit 320/390/834/1440px; reduced-motion navigation, auth, Library search and private contact details passed.", flush=True)


if __name__ == "__main__":
    main()
