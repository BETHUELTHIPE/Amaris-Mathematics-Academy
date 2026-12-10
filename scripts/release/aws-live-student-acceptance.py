"""Run real sandbox PayFast checkout and private staging workflows with disposable accounts."""
import json
import os
import re
import secrets
import subprocess
import sys
import time
from urllib.error import HTTPError
from urllib.parse import quote, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from playwright.sync_api import Error as BrowserError, TimeoutError as BrowserTimeout, sync_playwright

PROJECT = "atyhhjwwxgzeurnwayay"
AUTH = f"https://{PROJECT}.supabase.co/auth/v1"
SITE = "https://16.171.164.5"
API = SITE + "/api/v1"
GATEWAY = "https://sandbox.payfast.co.za/eng/process"
RUN = os.environ["GITHUB_RUN_ID"] + "-" + os.environ["GITHUB_RUN_ATTEMPT"]
SLUG = "amaris-qa-" + RUN
DOMAIN = "amaris-payfast-qa.invalid"
PUBLIC = os.environ["QA_PUBLIC_KEY"]
FIXTURE = "scripts/release/aws-live-student-fixture.sh"


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def request(url, *, method="GET", headers=None, payload=None):
    headers = dict(headers or {})
    if isinstance(payload, dict):
        headers["Content-Type"] = "application/json"
        payload = json.dumps(payload).encode()
    req = Request(url, data=payload, method=method, headers=headers)
    try:
        with build_opener(NoRedirect()).open(req, timeout=18) as reply:
            return reply.status, dict(reply.headers), reply.read(2_000_000)
    except HTTPError as error:
        return error.code, {}, b""


def need(call, status, operation):
    assert call[0] == status, f"{operation}: HTTP {call[0]}, expected {status}"
    return json.loads(call[2])


def fixture(action, *args):
    run = subprocess.run(
        ["bash", "deploy/aws/ecs/run-on-host.sh", "i-02855f007d15af597", FIXTURE, action, RUN, *args],
        text=True, capture_output=True, timeout=155,
    )
    for line in run.stdout.splitlines():
        if line.startswith(("PASS:", "QA_", "Booking omitted", "Disposed", "Test media cleanup")):
            print(line, flush=True)
    if run.returncode:
        safe = [line for line in (run.stdout + run.stderr).splitlines()
                if re.search(r"(?:AssertionError|AttributeError|FieldError|ValueError|AccessDenied|Forbidden|ReadTimeout|botocore\.exceptions|ValidationError|Intrinsic task script)", line)]
        for line in safe[-5:]:
            print(re.sub(r"(https?://\S+|\b[\w.+-]+@[\w.-]+)", "[redacted]", line)[:300], flush=True)
        raise RuntimeError("AWS staging fixture operation failed: " + action)
    return run.stdout


def provision(admin, alias, created):
    email = alias + "-" + RUN + "@" + DOMAIN
    password = secrets.token_urlsafe(44) + "!9aA"
    created_response = request(AUTH + "/admin/users", method="POST", headers=admin, payload={
        "email": email, "password": password, "email_confirm": True,
        "user_metadata": {"first_name": "Acceptance", "last_name": "Student"},
    })
    assert created_response[0] in (200, 201), f"Staging test user creation HTTP {created_response[0]}"
    user = json.loads(created_response[2])
    uid = user["id"]
    assert re.fullmatch(r"[0-9a-f-]{36}", uid) and user["email"].lower() == email
    created.append(uid)
    session = need(request(AUTH + "/token?grant_type=password", method="POST", headers={"apikey": PUBLIC},
                           payload={"email": email, "password": password}), 200, "Test password login")
    assert session["user"]["email_confirmed_at"] and session["user"]["id"] == uid
    return email, password, {"Authorization": "Bearer " + session["access_token"]}


def signed_in(browser, student, width=320):
    email, password, _ = student
    context = browser.new_context(viewport={"width": width, "height": 850})
    def allowed(route):
        url = urlsplit(route.request.url)
        if route.request.method not in ("GET", "HEAD", "OPTIONS") and url.hostname not in (
            urlsplit(SITE).hostname, f"{PROJECT}.supabase.co", "sandbox.payfast.co.za"
        ):
            return route.abort()
        return route.continue_()
    context.route("**/*", allowed)
    page = context.new_page()
    print("CHECK: opening the staging login page.", flush=True)
    page.goto(SITE + "/login?next=" + quote("/courses/" + SLUG, safe=""), wait_until="domcontentloaded")
    password_form = page.locator("form").filter(has=page.locator('input[name="password"]'))
    password_form.locator('input[name="email"]').fill(email)
    password_form.locator('input[name="password"]').fill(password)
    password_form.get_by_role("button", name="Log in securely", exact=True).click()
    print("CHECK: submitted the login form.", flush=True)
    page.wait_for_url(lambda url: urlsplit(url).path == "/courses/" + SLUG, timeout=35000)
    page.get_by_role("heading", name="Amaris staging sandbox test " + RUN).wait_for()
    return page


def payment_fields(page):
    return page.locator('form').filter(has=page.get_by_role("button", name="Continue to PayFast", exact=True))


def hosted_payment(page):
    try:
        payment_fields(page).get_by_role("button", name="Continue to PayFast", exact=True).click(no_wait_after=True, timeout=30000)
        page.wait_for_url(lambda url: urlsplit(url).hostname == "sandbox.payfast.co.za", wait_until="domcontentloaded", timeout=75000)
        page.get_by_text("Complete Payment", exact=True).wait_for(timeout=25000)
        print("PASS: storefront form reached the official PayFast Sandbox wallet.", flush=True)
        page.get_by_text("Complete Payment", exact=True).click(no_wait_after=True, timeout=30000)
        page.get_by_text("Your payment was successful!", exact=False).wait_for(timeout=70000)
        print("PASS: PayFast Sandbox confirmed that its test wallet payment succeeded.", flush=True)
    except BrowserError:
        print("Sandbox browser checkpoint:", urlsplit(page.url).hostname or "local", urlsplit(page.url).path, flush=True)
        raise RuntimeError("PayFast Sandbox completion expected UI not reached.") from None


def poll(read, accepted, description, seconds=190):
    until = time.monotonic() + seconds
    while time.monotonic() < until:
        status = read()
        if status[0] == 200:
            value = json.loads(status[2])
            if accepted(value):
                return value
        time.sleep(5)
    raise RuntimeError("No verified state from " + description)


def invoice(path, owner, other):
    paid = request(API + path, headers=owner)
    assert paid[0] == 200 and paid[2].startswith(b"%PDF-"), "Private invoice PDF could not be downloaded."
    assert request(API + path, headers=other)[0] == 404
    print("PASS: a private invoice PDF was issued and another verified student was denied access.", flush=True)


def course_journey(browser, buyer, outsider):
    _, _, owner = buyer
    _, _, other = outsider
    details = SITE + "/courses/" + SLUG
    course_title = "Amaris staging sandbox test " + RUN
    lesson_path = API + "/student/lessons/" + SLUG + "/fixture-lesson/"
    anonymous = browser.new_page(viewport={"width": 320, "height": 850})
    public_api = request(API + "/courses/" + SLUG + "/")
    print("CHECK: public fixture API HTTP", public_api[0], flush=True)
    response = anonymous.goto(details, wait_until="domcontentloaded")
    print("CHECK: initial course detail HTTP", response.status if response else None,
          "expected heading", anonymous.get_by_role("heading", name=course_title).count(), flush=True)
    anonymous.get_by_role("link", name="Register to enrol", exact=True).wait_for()
    print("PASS: anonymous browser opened the course with register-to-enrol access control.", flush=True)
    assert request(lesson_path)[0] in (401, 403, 404)
    anonymous.close()
    page = signed_in(browser, buyer)
    assert request(lesson_path, headers=owner)[0] == 404
    print("CHECK: authenticated course detail opened.", flush=True)
    page.get_by_role("link", name="Continue to enrol", exact=True).click()
    print("CHECK: storefront checkout navigation requested.", flush=True)
    form = payment_fields(page)
    form.wait_for(timeout=30000)
    assert form.get_attribute("action") == GATEWAY and form.get_attribute("method").lower() == "post"
    value = lambda name: form.locator('input[name="' + name + '"]').input_value()
    reference = value("m_payment_id")
    assert re.fullmatch(r"PF-[A-Za-z0-9_-]+", reference)
    assert value("amount") == "5.00" and value("custom_str2") == SLUG
    assert value("notify_url") == API + "/payfast/itn/"
    assert value("email_address") == buyer[0] and re.fullmatch(r"[0-9a-f]{32}", value("signature"))
    after_payment = value("return_url")
    parts = urlsplit(after_payment)
    assert f"{parts.scheme}://{parts.netloc}" == SITE and parts.path == "/payments/pending"
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1")
    pending = need(request(f"{API}/student/payments/{reference}/", headers=owner), 200, "Owner pending state")
    assert pending["status"] == "pending" and not pending["paid_at"]
    assert request(lesson_path, headers=owner)[0] == 404
    page.reload(wait_until="domcontentloaded")
    payment_fields(page).wait_for()
    assert payment_fields(page).locator('input[name="m_payment_id"]').input_value() == reference
    assert "QA_ORDER_COUNT:1" in fixture("order-count")
    print("PASS: courses page to 320px signed checkout; reload reused one pending order and granted no access.", flush=True)
    try:
        hosted_payment(page)
        paid = poll(lambda: request(f"{API}/student/payments/{reference}/", headers=owner),
                    lambda result: result["status"] == "paid" and result["paid_at"] and result["enrollment_status"] == "active",
                    "PayFast course ITN and enrollment")
        assert paid["course_slug"] == SLUG
        assert "QA_SETTLED:yes" in fixture("payment-state", reference)
        print("PASS: genuine PayFast Sandbox ITN settled the named order exactly once in the staging ledger.", flush=True)
        page.goto(after_payment, wait_until="domcontentloaded")
        page.goto(SITE + "/dashboard/orders", wait_until="domcontentloaded")
        row = page.locator("article").filter(has_text=course_title)
        row.get_by_role("link", name="Download invoice").wait_for(timeout=35000)
        invoice_href = row.get_by_role("link", name="Download invoice").get_attribute("href")
        assert invoice_href == "/dashboard/orders/invoice?reference=" + reference
        ui_invoice = page.request.get(SITE + invoice_href)
        if ui_invoice.status == 200 and ui_invoice.body().startswith(b"%PDF-"):
            print("PASS: Orders & Payments displays an owner-only downloadable PDF.", flush=True)
        else:
            print("FINDING: Orders & Payments invoice link did not deliver a PDF, HTTP", ui_invoice.status, flush=True)
        invoice(f"/student/orders/{reference}/invoice/", owner, other)
        second = signed_in(browser, outsider, width=390)
        assert second.request.get(SITE + invoice_href).status in (401,403,404,503)
        assert request(lesson_path, headers=other)[0] == 404
        assert request(lesson_path, headers=owner)[0] == 200
        page.goto(SITE + "/dashboard", wait_until="domcontentloaded")
        first_lesson = page.get_by_role("link").filter(has_text=course_title)
        first_lesson.wait_for(timeout=35000)
        assert first_lesson.get_attribute("href") == "/learn/" + SLUG + "/fixture-lesson"
        first_lesson.click()
        page.get_by_role("heading", name="Acceptance lesson").wait_for(timeout=25000)
        print("PASS: paying student opened the protected lesson from their dashboard; unpaid account was denied.", flush=True)
        # Reopen review as a read-only probe. Do not submit a second gateway payment.
        page.goto(SITE + "/checkout/" + SLUG, wait_until="domcontentloaded")
        if payment_fields(page).count():
            print("FINDING: a settled course still renders a new PayFast submission button. No second payment attempted.", flush=True)
        assert "QA_ORDER_COUNT:1" in fixture("order-count")
    except Exception:
        fixture("payment-state", reference, "diagnostic")
        raise


def main():
    assert PUBLIC and os.environ["SUPABASE_ACCESS_TOKEN"]
    rows = need(request(f"https://api.supabase.com/v1/projects/{PROJECT}/api-keys?reveal=true",
                        headers={"Authorization":"Bearer " + os.environ["SUPABASE_ACCESS_TOKEN"]}), 200, "Staging key permission")
    key = next(row["api_key"] for row in rows if row.get("name") == "service_role" and row.get("api_key","").startswith("eyJ"))
    admin = {"apikey":key, "Authorization":"Bearer " + key}
    created = []
    started = False
    try:
        fixture("preflight")
        owner = provision(admin, "buyer", created)
        other = provision(admin, "other", created)
        started = True
        fixture("prepare")
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(executable_path=os.environ["CHROME"], args=["--no-sandbox"],
                env={k: os.environ[k] for k in ("PATH","HOME","LANG","LC_ALL","TZ","TMPDIR") if k in os.environ})
            try:
                course_journey(browser, owner, other)
            finally:
                browser.close()
    finally:
        try:
            if started:
                fixture("cleanup")
        finally:
            results = [request(AUTH + "/admin/users/" + uid, method="DELETE", headers=admin)[0] for uid in created]
            assert all(status in (200,204) for status in results), "Disposable Auth cleanup not fully verified."
            if created:
                print("PASS: all disposable staging Auth users removed. No real customer address used.", flush=True)

if __name__ == "__main__":
    try:
        main()
    except (BrowserTimeout, BrowserError) as browser_error:
        marker = next((kind for kind in ("net::ERR_CERT_AUTHORITY_INVALID", "strict mode violation", "ERR_HTTP_RESPONSE_CODE_FAILURE", "ERR_CONNECTION", "NS_ERROR", "ERR_ABORTED", "Timeout") if kind in str(browser_error)), "unexpected browser error")
        print("Acceptance browser stopped:", marker, flush=True)
        sys.exit(1)
    except Exception as error:
        print("Acceptance stopped:", str(error) if isinstance(error,(AssertionError,RuntimeError)) else type(error).__name__, flush=True)
        sys.exit(1)
