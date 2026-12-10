"""Storefront checkout against real isolated Django and PostgreSQL, no external payment."""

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
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from playwright.sync_api import expect, sync_playwright

ORIGIN = "http://127.0.0.1:3000"
AUTH_ORIGIN = "http://127.0.0.1:8899"
API_ORIGIN = "http://127.0.0.1:8000"
ROOT = os.environ["GITHUB_WORKSPACE"] + "/backend"
SLUG = "qa-storefront-course"
TITLE = "QA Storefront Mathematics"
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

def django(source, **env):
    return subprocess.check_output(
        [sys.executable, "manage.py", "shell", "-i", "python", "-c", source],
        env={**os.environ, **env}, cwd=ROOT, text=True,
    )


def seed():
    django("""
from content.models import Course, CourseCategory, CourseModule, Lesson
category = CourseCategory.objects.create(name="Student QA", slug="student-qa")
course = Course.objects.create(category=category, title="QA Storefront Mathematics",
    slug="qa-storefront-course", short_description="Isolated course", description="Synthetic test course",
    curriculum="CAPS", academic_level="Grade 12", price="950.00", status=Course.Status.PUBLISHED)
module = CourseModule.objects.create(course=course, title="Synthetic module", order=1, is_published=True)
Lesson.objects.create(module=module, slug="first-lesson", title="QA Protected Lesson", order=1, is_published=True)
""")


def count_payments(expected):
    django("""
from content.models import Payment
import os
assert Payment.objects.filter(course__slug="qa-storefront-course").count() == int(os.environ["QA_EXPECT"])
""", QA_EXPECT=str(expected))


def settle(reference):
    assert re.fullmatch(r"PF-[A-Za-z0-9_-]+", reference)
    django("""
from content.models import Payment, Enrollment
from content.payment_models import Invoice
from content.services.payments import process_payfast_notification
from types import SimpleNamespace
import os
order = Payment.objects.get(reference=os.environ["QA_REFERENCE"])
assert order.status == "pending" and order.student.email == "owner@example.test"
payload = {"m_payment_id": order.reference, "pf_payment_id": "isolated-course-gateway",
    "payment_status": "COMPLETE", "amount_gross": "950.00", "signature": "never-sent",
    "custom_str1": str(order.student.supabase_user_id), "custom_str2": order.course.slug}
verifier = SimpleNamespace(verify_notification=lambda supplied: supplied == payload)
assert process_payfast_notification(payload, gateway=verifier).accepted
assert process_payfast_notification(payload, gateway=verifier).duplicate
assert Invoice.objects.filter(payment=order).count() == 1
assert Enrollment.objects.filter(student=order.student, course=order.course).count() == 1
""", QA_REFERENCE=reference)


def gate(page):
    return page.locator('form[action="https://sandbox.payfast.co.za/eng/process"]')


def fits(page):
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1")


def main():
    seed()
    auth = ThreadingHTTPServer(("127.0.0.1", 8899), AuthFixture)
    threading.Thread(target=auth.serve_forever, daemon=True).start()
    checkout = "/checkout/" + SLUG
    lesson = "/learn/" + SLUG + "/first-lesson"
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        owner, other = signed_context(browser, "owner", 320), signed_context(browser, "other", 390)
        for context in (owner, other):
            context.route("https://*.payfast.co.za/**", lambda route: route.abort())
        visitor = browser.new_page()
        visitor.goto(ORIGIN + checkout)
        visitor.wait_for_url("**/login?next=**")
        visitor.close()
        page = owner.new_page()
        page.goto(ORIGIN + "/courses/" + SLUG)
        expect(page.get_by_role("heading", name=TITLE)).to_be_visible()
        page.get_by_role("link", name="Continue to enrol").click()
        prepare = page.get_by_role("button", name="Prepare secure checkout")
        expect(prepare).to_be_visible()
        page.reload(wait_until="domcontentloaded")
        expect(prepare).to_be_visible()
        count_payments(0)
        assert page.request.post(ORIGIN + checkout + "/prepare",
            data="attempt=00000000-0000-4000-8000-000000000001",
            headers={"Origin": "https://foreign.example.test", "Content-Type": "application/x-www-form-urlencoded"}).status == 403
        count_payments(0)
        fits(page)
        prepare.click()
        expect(gate(page)).to_have_count(1)
        expect(page.locator('input[name="amount"]')).to_have_value("950.00")
        reference = page.locator('input[name="m_payment_id"]').input_value()
        fits(page)
        count_payments(1)
        page.goto(ORIGIN + checkout)
        prepare.click()
        expect(page.locator('input[name="m_payment_id"]')).to_have_value(reference)
        count_payments(1)
        response = page.request.get(API_ORIGIN + "/api/v1/student/lessons/" + SLUG + "/first-lesson/",
            headers={"Authorization": "Bearer " + TOKENS["owner@example.test"]["access_token"]})
        assert response.status == 404
        print("PASS: verified mobile course preview and reload wrote no order; canonical POST priced one pending order, foreign origin was denied, retry reused it, and unpaid access was blocked.", flush=True)
        settle(reference)
        page.goto(ORIGIN + "/dashboard/orders")
        link = page.get_by_role("link", name="Download invoice")
        expect(link).to_have_count(1, timeout=20000)
        invoice_url = ORIGIN + link.get_attribute("href")
        with page.expect_download() as downloading:
            link.click()
        with open(downloading.value.path(), "rb") as pdf:
            assert pdf.read(5) == b"%PDF-"
        assert other.request.get(invoice_url).status == 404
        outsider = other.request.get(API_ORIGIN + "/api/v1/student/lessons/" + SLUG + "/first-lesson/",
            headers={"Authorization": "Bearer " + TOKENS["other@example.test"]["access_token"]})
        assert outsider.status == 404
        page.goto(ORIGIN + "/dashboard")
        first = page.locator('a[href="' + lesson + '"]')
        expect(first).to_be_visible(timeout=20000)
        first.click()
        expect(page.get_by_role("heading", name="QA Protected Lesson")).to_be_visible()
        page.goto(ORIGIN + checkout)
        prepare.click()
        page.wait_for_url(ORIGIN + "/dashboard#my-courses", timeout=20000)
        expect(gate(page)).to_have_count(0)
        count_payments(1)
        print("PASS: synthetic verified settlement was replay-safe; one private invoice downloaded; owner opened the protected lesson; another account was denied and settled checkout could not reopen.", flush=True)
        browser.close()


if __name__ == "__main__":
    main()
