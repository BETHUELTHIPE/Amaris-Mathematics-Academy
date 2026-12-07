"""Read-only anonymous student-route audit against the discovered AWS staging site."""
import json
import os
import re
from pathlib import Path
import sys
from urllib.parse import urlsplit
from playwright.sync_api import sync_playwright

BASE = os.environ["AWS_STUDENT_BASE_URL"].rstrip("/")
ENGINE = os.environ.get("QA_BROWSER", "chromium")
OUT = Path(os.environ.get("QA_ARTIFACT_DIR", "artifacts/aws-browser")) / ENGINE
WIDTHS = (320, 390, 768, 1024, 1440)
ROUTES = (
    "/", "/courses", "/about", "/how-it-works", "/pricing", "/book-online-live-class",
    "/contact", "/login", "/register", "/forgot-password", "/reset-password",
    "/verify-email", "/session-expired", "/connection-lost", "/payments/pending",
    "/payments/failed", "/payments/cancelled", "/privacy", "/terms",
)
AUTH_GATES = (
    "/dashboard", "/documents", "/documents/invoice", "/documents/letterhead",
    "/learn/acceptance-capacity-mathematics/acceptance-algebra",
    "/checkout/caps-grade-12-mathematics",
    "/book-online-live-class/checkout?slot=00000000-0000-4000-8000-000000000000&topic=QA",
    "/book-online-live-class/confirmation",
)
VITALS = """(() => {
  window.__studentQA = {lcp: null, cls: 0};
  try { new PerformanceObserver(list => {
    for (const entry of list.getEntries()) window.__studentQA.lcp = entry.startTime;
  }).observe({type: 'largest-contentful-paint', buffered: true}); } catch {}
  try { new PerformanceObserver(list => {
    for (const entry of list.getEntries()) if (!entry.hadRecentInput) window.__studentQA.cls += entry.value;
  }).observe({type: 'layout-shift', buffered: true}); } catch {}
})();"""

def main():
    if not BASE.startswith(("http://", "https://")) or not os.environ.get("AWS_DISCOVERY_CONFIRMED"):
        raise RuntimeError("This audit is restricted to the explicitly discovered Amaris AWS staging endpoint.")
    OUT.mkdir(parents=True, exist_ok=True)
    results = []
    detailed_failures = 0
    with sync_playwright() as playwright:
        browser = getattr(playwright, ENGINE).launch(headless=True)
        try:
            for width in WIDTHS:
                context = browser.new_context(viewport={"width": width, "height": 900}, locale="en-ZA", timezone_id="Africa/Johannesburg", reduced_motion="reduce")
                context.add_init_script(VITALS)
                context.route("**/*", lambda route: route.continue_() if route.request.method in {"GET", "HEAD", "OPTIONS"} else route.abort())
                page = context.new_page()
                page.set_default_timeout(12000)
                dynamic = []
                try:
                    page.goto(BASE + "/courses", wait_until="domcontentloaded", timeout=45000)
                    page.wait_for_timeout(500)
                    dynamic = sorted(set(href for href in page.locator('a[href^="/courses/"]').evaluate_all("(links) => links.map(link => link.getAttribute('href'))") if href and "?" not in href))[:30]
                except Exception:
                    pass
                for path in (*ROUTES, *dynamic):
                    record = {"route": path, "browser": ENGINE, "width": width, "status": "FAIL"}
                    failures = []
                    errors = []
                    handler = lambda error: errors.append(type(error).__name__)
                    page.on("pageerror", handler)
                    try:
                        response = page.goto(BASE + path, wait_until="domcontentloaded", timeout=45000)
                        page.locator("body").wait_for()
                        page.wait_for_timeout(900)
                        record["http_status"] = response.status if response else None
                        record["resolved_path"] = urlsplit(page.url).path
                        if not response or response.status >= 400:
                            failures.append("HTTP response is not successful")
                        if urlsplit(page.url).hostname != urlsplit(BASE).hostname:
                            failures.append("Navigation left the staging host")
                        if page.locator("h1").count() != 1:
                            failures.append("Expected exactly one page heading")
                        layout = page.evaluate("""() => ({
                            viewport: window.innerWidth,
                            document: document.documentElement.scrollWidth,
                            body: document.body.scrollWidth,
                            offenders: Array.from(document.querySelectorAll('main *')).filter(el => {
                                const s = getComputedStyle(el), r = el.getBoundingClientRect();
                                return s.position !== 'fixed' && s.display !== 'none' && s.visibility !== 'hidden' &&
                                  r.width > 0 && (r.right > innerWidth + 1 || r.left < -1);
                            }).slice(0, 12).map(el => ({tag: el.tagName, id: el.id, classes: String(el.className).slice(0,160)}))
                        })""")
                        record["layout"] = layout
                        if max(layout["document"], layout["body"]) > width + 1:
                            failures.append("Horizontal page overflow")
                        record["timing"] = page.evaluate("""() => {
                            const n = performance.getEntriesByType('navigation')[0];
                            return {ttfb_ms: n ? n.responseStart - n.requestStart : null,
                              dom_content_loaded_ms: n ? n.domContentLoadedEventEnd : null,
                              observed_lcp_ms: window.__studentQA?.lcp,
                              observed_cls: window.__studentQA?.cls};
                        }""")
                        if errors:
                            failures.append("Uncaught browser error")
                        record["status"] = "FAIL" if failures else "PASS"
                        record["failures"] = failures
                        if failures or (width in (390, 1440) and path in ("/", "/courses", "/login", "/register", "/book-online-live-class")):
                            name = path.strip("/").replace("/", "-") or "home"
                            page.screenshot(path=str(OUT / f"{width}-{name}.png"), full_page=True, mask=[page.locator("input")])
                    except Exception as error:
                        record["failures"] = [type(error).__name__ + ": " + re.sub(r"(?i)(token|key|password|authorization)[=: ]+[^ ]+", "[redacted]", str(error).splitlines()[0])[:400]]
                    finally:
                        page.remove_listener("pageerror", handler)
                    results.append(record)
                    print(f'{record["status"]} {ENGINE} {width} {path}')
                    if record["status"] == "FAIL" and detailed_failures < 20:
                        print("AMARIS_BROWSER_FAILURE=" + json.dumps(record, separators=(",", ":")))
                        detailed_failures += 1
                for path in AUTH_GATES:
                    record = {"route": path, "browser": ENGINE, "width": width, "check": "anonymous-access-gate", "status": "FAIL"}
                    try:
                        response = page.goto(BASE + path, wait_until="domcontentloaded", timeout=45000)
                        page.wait_for_url(
                            lambda url: urlsplit(str(url)).hostname == urlsplit(BASE).hostname and
                            urlsplit(str(url)).path in {"/login", "/session-expired"},
                            timeout=15000,
                        )
                        current = urlsplit(page.url)
                        record["http_status"] = response.status if response else None
                        record["resolved_path"] = current.path
                        allowed = current.hostname == urlsplit(BASE).hostname and current.path in {"/login", "/session-expired"}
                        record["status"] = "PASS" if allowed else "FAIL"
                        if not allowed:
                            record["failures"] = ["Protected page did not require sign-in"]
                    except Exception as error:
                        record["failures"] = [type(error).__name__ + ": " + re.sub(r"(?i)(token|key|password|authorization)[=: ]+[^ ]+", "[redacted]", str(error).splitlines()[0])[:400]]
                    results.append(record)
                    print(f'{record["status"]} {ENGINE} {width} access-gate {path}')
                    if record["status"] != "PASS":
                        print("AMARIS_BROWSER_FAILURE=" + json.dumps(record, separators=(",", ":")))
                    if path == "/dashboard" and record["status"] != "PASS":
                        # Do not visit checkout pages unless anonymous identity was rejected.
                        break
                context.close()
        finally:
            browser.close()
    report = {
        "base_url": BASE, "browser": ENGINE, "results": results,
        "transport": os.environ.get("QA_TRANSPORT", "direct"),
        "source_url": os.environ.get("AWS_STUDENT_SOURCE_URL", BASE),
        "passed": sum(item["status"] == "PASS" for item in results),
        "failed": sum(item["status"] == "FAIL" for item in results),
        "scope": "Anonymous read-only AWS staging browser checks; non-GET requests blocked.",
        "not_run": ["Real signup/email verification/password login", "Authenticated course/lesson/progress journey",
                    "Sandbox checkout/settlement and booking confirmation", "Google OAuth", "Field Core Web Vitals/INP"],
        "performance_note": "Browser timing samples are unthrottled diagnostics, not field p75 or a Lighthouse pass."
    }
    (OUT / "results.json").write_text(json.dumps(report, indent=2) + "\n")
    with open(os.environ.get("GITHUB_STEP_SUMMARY", os.devnull), "a") as summary:
        summary.write(f"## AWS student browser checks: {ENGINE}\n\n{report['passed']} passed; {report['failed']} failed.\n\n")
        summary.write("Authenticated and payment journeys remain NOT RUN until a synthetic account and sandbox configuration are verified.\n")
    print("AMARIS_BROWSER_SUMMARY=" + json.dumps({"browser": ENGINE, "passed": report["passed"], "failed": report["failed"]}))
    return 1 if report["failed"] else 0

if __name__ == "__main__":
    raise SystemExit(main())
