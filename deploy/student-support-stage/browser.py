"""Verify the deployed student support invitation with synthetic staging accounts."""

import json
import os
import secrets
from urllib import error, request
from urllib.parse import quote, urlsplit
from uuid import UUID

from playwright.sync_api import Error as BrowserError
from playwright.sync_api import expect, sync_playwright

PROJECT = "atyhhjwwxgzeurnwayay"
MANAGEMENT = f"https://api.supabase.com/v1/projects/{PROJECT}"
AUTH = f"https://{PROJECT}.supabase.co/auth/v1"
ORIGINS = ("https://51.20.206.175", "https://16.171.164.5")
SUPPORT_PAGE = "/dashboard/complaint-or-suggestion"
API = "/api/student-support"


class NoRedirect(request.HTTPRedirectHandler):
    def redirect_request(self, *_args, **_kwargs):
        return None


def query(url, method, headers, expected, payload=None):
    client = request.build_opener(NoRedirect())
    data = json.dumps(payload).encode() if payload is not None else None
    req = request.Request(url, method=method, headers={**headers, "Content-Type": "application/json"}, data=data)
    try:
        with client.open(req, timeout=14) as response:
            assert response.status in expected
            body = response.read(500000)
        return json.loads(body) if body else None
    except error.HTTPError as exc:
        raise RuntimeError(f"Staging API returned HTTP {exc.code}") from None


def create_user(admin, label):
    email = f"support-release-{label}-{secrets.token_hex(7)}@amaris-staging.invalid"
    password = secrets.token_urlsafe(32) + "!9aA"
    user = query(
        AUTH + "/admin/users", "POST", admin, {200, 201},
        {"email": email, "password": password, "email_confirm": True, "user_metadata": {"full_name": "Staging Support"}},
    )
    identifier = str(UUID(user["id"]))
    assert user["email"] == email
    return identifier, email, password


def sign_in(page, origin, user):
    _, email, password = user
    statuses = []
    host = urlsplit(origin).netloc
    page.on("response", lambda res: statuses.append((res.request.method, urlsplit(res.url).path, res.status))
            if urlsplit(res.url).netloc == host and urlsplit(res.url).path.rstrip("/") in
            {"/login", "/dashboard", SUPPORT_PAGE, "/verify-email", API} else None)
    page.goto(origin + "/login?next=" + quote(SUPPORT_PAGE, safe=""), wait_until="domcontentloaded")
    page.locator('input[name="email"]').first.fill(email)
    page.locator('input[name="password"]').fill(password)
    page.get_by_role("button", name="Log in securely").click()
    try:
        page.wait_for_url(lambda url: urlsplit(url).path == SUPPORT_PAGE and urlsplit(url).netloc == host,
                          wait_until="domcontentloaded", timeout=28000)
    except BrowserError:
        route = urlsplit(page.url).path
        print("STAGING_SUPPORT_SIGN_IN_REDIRECT_FAILED", route if route in
              {"/login", "/dashboard", SUPPORT_PAGE, "/verify-email", "/errors/429"} else "other",
              statuses[-8:], flush=True)
        raise
    assert any(c["secure"] and c["name"].startswith("sb-") and "auth-token" in c["name"]
               for c in page.context.cookies(origin))
    print("STAGING_SUPPORT_SIGN_IN_AND_RETURN_ROUTE_OK", flush=True)


def check_browser(origin, owner, visitor):
    suggestion = "Please add a timetable view. Synthetic QA " + secrets.token_hex(5)
    complaint = "Please guide me on what to do when my class was cancelled."
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=os.environ["CHROME"])
        try:
            with browser.new_context(viewport={"width": 390, "height": 844}) as context:
                page = context.new_page()
                assert context.request.get(origin + API).status == 401
                sign_in(page, origin, owner)
                expect(page.get_by_role("heading", name="Welcome, Staging Support")).to_be_visible()
                message = page.get_by_label("Your message")
                expect(message).to_be_enabled(timeout=18000)
                message.fill(complaint)
                page.get_by_role("button", name="Send complaint").click()
                unhappy = page.get_by_role("button", name="I’m still unhappy")
                expect(unhappy).to_be_visible(timeout=29000)
                opt_in = page.get_by_role("button", name="Yes, show me what to share")
                expect(opt_in).to_have_count(0)
                unhappy.click()
                expect(page.get_by_label("Support conversation history").locator('a[href="tel:+27714156665"]')).to_be_visible(timeout=16000)
                expect(opt_in).to_have_count(0)
                page.get_by_label("I want to submit").select_option("suggestion")
                message.fill(suggestion)
                page.get_by_role("button", name="Send suggestion").click()
                expect(page.get_by_text("Thank you for sharing your suggestion", exact=False)).to_be_visible(timeout=29000)
                opt_in.click()
                box = page.get_by_label("Ready-to-share invitation")
                expect(box).to_be_visible()
                copy = box.input_value()
                assert "/register" in copy and "071 415 6665" in copy
                assert suggestion not in copy and complaint not in copy and owner[1] not in copy
                assert page.get_by_role("link", name="WhatsApp Bethuel", exact=False).get_attribute("href") == "https://wa.me/27714156665"
                url = urlsplit(page.get_by_role("link", name="Share on WhatsApp").get_attribute("href"))
                assert url.netloc == "wa.me"
                assert page.evaluate("document.documentElement.scrollWidth === innerWidth")
                print("LIVE_MOBILE_COMPLAINT_ESCALATION_SUGGESTION_AND_PUBLIC_INVITATION_PASSED", flush=True)
            with browser.new_context(viewport={"width": 1366, "height": 900}) as context:
                page = context.new_page()
                sign_in(page, origin, visitor)
                expect(page.get_by_label("Your message")).to_be_enabled(timeout=18000)
                assert context.request.get(origin + API).json()["turns"] == []
                expect(page.get_by_text(suggestion, exact=True)).to_have_count(0)
                print("LIVE_SECOND_STUDENT_CANNOT_SEE_PRIVATE_HISTORY", flush=True)
            with browser.new_context(viewport={"width": 1366, "height": 900}) as context:
                page = context.new_page()
                sign_in(page, origin, owner)
                expect(page.get_by_text(suggestion, exact=True)).to_be_visible(timeout=18000)
                page.get_by_role("button", name="No, thanks").click()
                expect(page.get_by_role("heading", name="Share Amaris")).to_have_count(0)
                page.get_by_role("button", name="Clear chat", exact=True).click()
                page.get_by_role("button", name="Yes, clear chat").click()
                expect(page.get_by_text("Your chat history has been cleared.")).to_be_visible(timeout=16000)
                assert context.request.get(origin + API).json()["turns"] == []
                print("LIVE_DESKTOP_PERSISTENCE_OPT_OUT_AND_CLEAR_PASSED", flush=True)
        finally:
            browser.close()


def sql(operator, body, *, read_only):
    return query(
        MANAGEMENT + "/database/query", "POST", operator, {200, 201},
        {"query": body, "read_only": read_only},
    )


def cleanup(users, admin, operator, schema):
    failures = []
    for uid, email, _ in users:
        assert email.startswith("support-release-") and email.endswith("@amaris-staging.invalid")
        assert "'" not in email and str(UUID(uid)) == uid
        predicate = f"supabase_user_id = '{uid}'::uuid AND email = '{email}'"
        scope = f"SELECT id FROM {schema}.content_studentrecord WHERE {predicate}"
        threads = f"SELECT id FROM {schema}.student_support_studentsupportthread WHERE student_id IN ({scope})"
        try:
            sql(operator, (
                "BEGIN; "
                f"DELETE FROM {schema}.student_support_studentsupportturn WHERE thread_id IN ({threads}); "
                f"DELETE FROM {schema}.student_support_studentsupportthread WHERE student_id IN ({scope}); "
                f"DELETE FROM {schema}.content_studentrecord WHERE {predicate}; COMMIT;"
            ), read_only=False)
        except (RuntimeError, OSError, ValueError, AssertionError) as failure:
            failures.append(type(failure).__name__)
        try:
            query(AUTH + "/admin/users/" + uid, "DELETE", admin, {200, 204})
        except (RuntimeError, OSError, ValueError, AssertionError) as failure:
            failures.append(type(failure).__name__)
    if failures:
        raise RuntimeError("Staging synthetic cleanup needs attention")
    print("STAGING_SYNTHETIC_ACCOUNTS_AND_HISTORY_REMOVED", flush=True)


def main():
    origin = None
    for candidate in ORIGINS:
        try:
            with request.build_opener(NoRedirect()).open(candidate + "/login", timeout=12) as response:
                assert response.status == 200 and response.geturl() == candidate + "/login"
            origin = candidate
            break
        except (OSError, AssertionError):
            continue
    if origin is None:
        raise RuntimeError("No staging gateway passed HTTPS certificate validation")
    print("STAGING_HTTPS_CERTIFICATE_AND_LOGIN_PASSED", flush=True)

    try:
        request.build_opener(NoRedirect()).open(origin + API, timeout=10)
    except error.HTTPError as response:
        assert response.code == 401 and "no-store" in response.headers["Cache-Control"]
    else:
        raise RuntimeError("Staging support API did not require authentication")

    operator = {"Authorization": "Bearer " + os.environ["SUPABASE_ACCESS_TOKEN"]}
    schemas = sql(operator, """
        SELECT table_schema AS name FROM information_schema.tables
        WHERE table_name IN ('student_support_studentsupportthread',
            'student_support_studentsupportturn', 'content_studentrecord')
        GROUP BY table_schema HAVING count(DISTINCT table_name) = 3
    """, read_only=True)
    schema, = [row["name"] for row in schemas]
    assert schema.isidentifier() and schema.isascii()
    schema = f'"{schema}"'
    api_keys = query(MANAGEMENT + "/api-keys?reveal=true", "GET", operator, {200})
    key, = [row["api_key"] for row in api_keys if row.get("name") == "service_role" and row.get("api_key", "").startswith("eyJ")]
    admin = {"apikey": key, "Authorization": "Bearer " + key}
    users = []
    try:
        for label in ("owner", "visitor"):
            users.append(create_user(admin, label))
        check_browser(origin, *users)
    finally:
        cleanup(users, admin, operator, schema)


if __name__ == "__main__":
    try:
        main()
    except (BrowserError, RuntimeError, OSError, ValueError, KeyError, AssertionError) as failure:
        raise SystemExit("Staging browser check stopped: " + type(failure).__name__) from None
