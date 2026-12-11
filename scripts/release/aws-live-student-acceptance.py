"""Run real sandbox PayFast checkout and private staging workflows with disposable accounts."""
import base64
import html
import json
import os
import re
import secrets
import subprocess
import sys
import time
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlsplit, urlunsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from playwright.sync_api import Error as BrowserError, sync_playwright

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
        ["bash", "deploy/aws/ecs/run-on-host.sh", os.environ["QA_HOST"], FIXTURE, action, RUN, *args],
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
    return {"Authorization": "Bearer " + session["access_token"]}, email, password


def browser_checkout(page, email, password):
    from urllib.parse import quote
    continue_to = "/courses/" + SLUG
    page.goto(SITE + "/login?next=" + quote(continue_to, safe=""), wait_until="domcontentloaded")
    page.locator('input[name="email"]').first.fill(email)
    page.locator('input[name="password"]').fill(password)
    page.get_by_role("button", name="Log in securely").click()
    page.wait_for_url(lambda url: urlsplit(url).path == continue_to, timeout=30000)
    page.get_by_role("link", name="Continue to enrol").click()
    page.wait_for_url(lambda url: urlsplit(url).path == "/checkout/" + SLUG, timeout=30000)
    button = page.get_by_role("button", name="Continue to PayFast")
    button.wait_for()
    form = button.locator("xpath=ancestor::form")
    assert form.get_attribute("action") == GATEWAY
    fields = lambda name: form.locator(f'input[name="{name}"]').input_value()
    assert fields("notify_url") == API + "/payfast/itn/"
    assert fields("email_address") == email and email.endswith("@" + DOMAIN)
    assert fields("amount") == "5.00" and re.fullmatch(r"[0-9a-f]{32}", fields("signature"))
    reference = fields("m_payment_id")
    assert re.fullmatch(r"PF-[a-z0-9-]+", reference)
    print("PASS: verified student signed in through Amaris and opened a signed R5.00 sandbox checkout.", flush=True)
    return reference, button


def hosted_payment(page, button):
    try:
        button.click(no_wait_after=True, timeout=30000)
        page.wait_for_url(lambda url: urlsplit(url).hostname == "sandbox.payfast.co.za", wait_until="domcontentloaded", timeout=75000)
        page.get_by_text("Complete Payment", exact=True).wait_for(timeout=25000)
        print("PASS: reached the official PayFast Sandbox completion screen.", flush=True)
        page.get_by_text("Complete Payment", exact=True).click(no_wait_after=True, timeout=30000)
        page.get_by_text("Your payment was successful!", exact=False).wait_for(timeout=70000)
        print("PASS: PayFast Sandbox confirmed that its test wallet payment succeeded.", flush=True)
    except BrowserError:
        print("PayFast Sandbox browser checkpoint:", urlsplit(page.url).hostname or "local",
              urlsplit(page.url).path, flush=True)
        raise RuntimeError("PayFast Sandbox completion could not be reached with the expected UI.") from None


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


def course_journey(browser, account, other_account):
    owner, email, password = account
    other = other_account[0]
    lesson_path = API + "/student/lessons/" + SLUG + "/fixture-lesson/"
    assert request(lesson_path, headers=owner)[0] == 404
    page = browser.new_page(viewport={"width": 390, "height": 844})
    reference = None
    try:
        reference, button = browser_checkout(page, email, password)
        fixture("tracker-pending", reference)
        hosted_payment(page, button)
        paid = poll(lambda: request(f"{API}/student/payments/{reference}/", headers=owner),
                    lambda result: result["status"] == "paid" and result["paid_at"] and result["enrollment_status"] == "active",
                    "PayFast course ITN and enrollment")
        assert paid["course_slug"] == SLUG
        print("PASS: PayFast Sandbox ITN settled the course and activated enrollment.", flush=True)
        invoice(f"/student/orders/{reference}/invoice/", owner, other)
        assert need(request(lesson_path, headers=owner), 200, "Paid lesson")["lesson"]["title"] == "Acceptance lesson"
        assert request(lesson_path, headers=other)[0] == 404
        print("PASS: the buying student received lesson access and another verified student was denied.", flush=True)
        assert "QA_SETTLED:yes" in fixture("payment-state", reference)
        fixture("tracker-paid", reference)
        page.goto(SITE + "/dashboard", wait_until="domcontentloaded")
        section = page.locator("#my-courses")
        section.get_by_text("Amaris staging sandbox test " + RUN, exact=True).wait_for(timeout=20000)
        section.get_by_role("link", name=re.compile("Amaris staging sandbox test")).click()
        page.get_by_role("heading", name="Acceptance lesson", exact=True).wait_for(timeout=20000)
        page.goto(SITE + "/dashboard/orders", wait_until="domcontentloaded")
        article = page.locator("article").filter(has_text=reference)
        article.get_by_role("link", name=re.compile("invoice", re.I)).wait_for(timeout=15000)
        print("PASS: same signed-in student opened paid lesson from My Courses and saw the private invoice in Orders.", flush=True)
    except BrowserError as exc:
        print("Browser checkpoint:", urlsplit(page.url).hostname, urlsplit(page.url).path, type(exc).__name__, flush=True)
        raise RuntimeError("Browser course journey did not reach the expected page.") from None
    finally:
        page.close()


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
            browser = playwright.chromium.launch(executable_path=os.environ["CHROME"], args=["--no-sandbox"])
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
    except Exception as error:
        print("Acceptance stopped:", str(error) if isinstance(error,(AssertionError,RuntimeError)) else type(error).__name__, flush=True)
        sys.exit(1)