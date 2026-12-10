"""Real frontend and Django over localhost, with strictly synthetic Auth and gateway verification."""

import base64
import hashlib
import hmac
import json
import os
import re
import subprocess
import sys
import threading
import time
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from zoneinfo import ZoneInfo

from playwright.sync_api import expect, sync_playwright

ORIGIN = "http://127.0.0.1:3000"
AUTH_ORIGIN = "http://127.0.0.1:8899"
API_ORIGIN = "http://127.0.0.1:8000"
ROOT = os.environ["GITHUB_WORKSPACE"] + "/sealed-backend/backend"
STUDENTS = {
    who: {
        "id": f"00000000-0000-4000-8000-00000000010{index}",
        "email": f"{who}@example.test",
        "aud": "authenticated",
        "role": "authenticated",
        "email_confirmed_at": "2026-01-01T00:00:00.000Z",
        "created_at": "2026-01-01T00:00:00.000Z",
        "app_metadata": {"provider": "email", "providers": ["email"]},
        "user_metadata": {"first_name": "Synthetic", "last_name": who.title()},
        "identities": [],
    }
    for index, who in enumerate(("owner", "other"), 1)
}

def b64(value):
    return base64.urlsafe_b64encode(value).decode().rstrip("=")

def tokens():
    expires = int(time.time()) + 1800
    for user in STUDENTS.values():
        claims = {
            "sub": user["id"], "iat": expires - 1800, "exp": expires,
            "email": user["email"], "user_metadata": user["user_metadata"],
            "role": "authenticated", "aud": "authenticated", "iss": AUTH_ORIGIN + "/auth/v1",
        }
        segments = [b64(json.dumps(obj).encode()) for obj in ({"alg":"HS256","typ":"JWT"}, claims)]
        body = ".".join(segments)
        token = body + "." + b64(hmac.new(b"isolated-fixture-key", body.encode(), hashlib.sha256).digest())
        yield user["email"], {
            "access_token": token, "refresh_token": "isolated-test-refresh",
            "expires_at": expires, "expires_in": 1800, "token_type": "bearer", "user": user,
        }

TOKENS = dict(tokens())

class AuthFixture(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        value = self.headers.get("Authorization", "")
        user = next((item["user"] for item in TOKENS.values() if value == "Bearer " + item["access_token"]), None)
        if self.path == "/auth/v1/user" and user:
            self.send_response(200)
            response = user
        else:
            self.send_response(401)
            response = {"message": "Synthetic Auth does not recognize this request."}
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(json.dumps(response).encode())

def signed_context(browser, who, width):
    context = browser.new_context(viewport={"width": width, "height": 780}, accept_downloads=True)
    signed = TOKENS[f"{who}@example.test"]
    context.add_cookies([{
        "name": "sb-127-auth-token", "value": "base64-" + b64(json.dumps(signed).encode()),
        "url": ORIGIN + "/", "httpOnly": True, "sameSite": "Lax",
    }])
    return context

def verify_synthetic_provider_callback(reference):
    assert re.fullmatch(r"SUB-[A-F0-9]{32}", reference)
    script = """
from content.subscription_models import CurriculumSubscription
from content.services.subscriptions import process_subscription_notification
from types import SimpleNamespace
import os
order = CurriculumSubscription.objects.get(reference=os.environ["RUN_SUB_REF"])
assert order.status == "pending" and order.gateway_mode == "sandbox"
payload = {
    "m_payment_id": order.reference, "merchant_id": "10000100", "amount_gross": str(order.amount),
    "pf_payment_id": "browser-synthetic", "payment_status": "COMPLETE",
    "custom_str1": str(order.student.supabase_user_id), "custom_str2": f"{order.curriculum}:{order.months}",
}
fixture = SimpleNamespace(verify_notification=lambda candidate: candidate == payload)
assert process_subscription_notification(payload, gateway=fixture).accepted
assert process_subscription_notification(payload, gateway=fixture).duplicate
"""
    subprocess.run([sys.executable, "manage.py", "shell", "-i", "python", "-c", script],
                   env={**os.environ, "RUN_SUB_REF": reference}, cwd=ROOT, check=True, stdout=subprocess.DEVNULL)

def screen_fits(page):
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1"), page.url

def main():
    auth = ThreadingHTTPServer(("127.0.0.1", 8899), AuthFixture)
    threading.Thread(target=auth.serve_forever, daemon=True).start()
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        visitor = browser.new_page(viewport={"width": 320, "height": 780})
        visitor.goto(ORIGIN + "/subscriptions/4-months")
        visitor.wait_for_url("**/login?next=**")
        visitor.close()
        print("PASS: anonymous visitors cannot open the prepared checkout form.")
        owner = signed_context(browser, "owner", 320)
        page = owner.new_page()
        page.goto(ORIGIN + "/subscriptions")
        expect(page.get_by_text("R3,800 upfront for 4 calendar months")).to_be_visible()
        expect(page.get_by_text("R7,600 upfront for 8 calendar months")).to_be_visible()
        expect(page.get_by_text("Two 2-hour one-to-one Zoom sessions every week", exact=False)).to_be_visible()
        screen_fits(page)
        page.get_by_role("link", name="View 4-month plan").click()
        expect(page.get_by_label("Choose one curriculum")).to_be_visible()
        page.get_by_label("Choose one curriculum").select_option("caps")
        screen_fits(page)
        page.get_by_role("button", name="Create Sandbox checkout").click()
        expect(page.get_by_role("heading", name="PayFast Sandbox checkout")).to_be_visible()
        expect(page.locator('form[action="https://sandbox.payfast.co.za/eng/process"]')).to_have_count(1)
        expect(page.locator('input[name="amount"]')).to_have_value("3800.00")
        reference = page.locator('input[name="m_payment_id"]').input_value()
        assert re.fullmatch(r"SUB-[A-F0-9]{32}", reference)
        screen_fits(page)
        print("PASS: signed-in 320px student creates a server-priced Sandbox checkout. No external form submission.")
        page.goto(ORIGIN + "/subscriptions/status?reference=" + reference + "&cancelled=1")
        expect(page.get_by_text("Awaiting verified payment", exact=False)).to_be_visible()
        expect(page.get_by_text("Only verified provider information", exact=False)).to_be_visible()
        assert page.get_by_role("button", name="Request this two-hour lesson").count() == 0
        verify_synthetic_provider_callback(reference)
        page.reload()
        expect(page.get_by_text("Payment verified", exact=False)).to_be_visible()
        expect(page.get_by_role("link", name="Download private invoice")).to_be_visible()
        with page.expect_download() as event:
            page.get_by_role("link", name="Download private invoice").click()
        with open(event.value.path(), "rb") as invoice:
            assert invoice.read(5) == b"%PDF-"

        now = datetime.now(ZoneInfo("Africa/Johannesburg"))
        monday = (now + timedelta(days=7 - now.weekday())).replace(hour=10, minute=0, second=0, microsecond=0)
        for index in range(3):
            page.get_by_label("Preferred start in South African time").fill((monday + timedelta(days=index)).strftime("%Y-%m-%dT%H:%M"))
            page.get_by_role("button", name="Request this two-hour lesson").click()
            expected = "Preferred time saved" if index < 2 else "The requested time was not saved"
            expect(page.get_by_text(expected, exact=False)).to_be_visible()
            screen_fits(page)
        assert page.get_by_text("Requested · 120 minutes", exact=False).count() == 2
        expect(page.get_by_text("These are not bookings", exact=False)).to_be_visible()

        page.set_viewport_size({"width": 390, "height": 830})
        screen_fits(page)
        other = signed_context(browser, "other", 390)
        result = other.request.get(ORIGIN + "/subscriptions/invoice/" + reference)
        assert result.status == 404
        print("PASS: verified synthetic settlement, owner-only real PDF, two SAST requests/week and private cross-student denial at 320px/390px.")
        browser.close()

if __name__ == "__main__":
    main()
