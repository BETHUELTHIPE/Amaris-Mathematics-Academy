"""Verify the deployed Assistant through real staging authentication and privacy checks."""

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
ORIGINS = ("https://16.171.164.5", "https://51.20.206.175")
GUIDE = "/ai-guide?assistant=open"
API = "/api/assistant"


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
    email = f"assistant-release-{label}-{secrets.token_hex(7)}@amaris-staging.invalid"
    password = secrets.token_urlsafe(32) + "!9aA"
    user = query(
        AUTH + "/admin/users", "POST", admin, {200, 201},
        {"email": email, "password": password, "email_confirm": True, "user_metadata": {"full_name": "Staging Test"}},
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
            {"/login", "/dashboard", "/ai-guide", "/verify-email", "/api/assistant"} else None)
    page.goto(origin + "/login?next=" + quote(GUIDE, safe=""), wait_until="domcontentloaded")
    page.locator('input[name="email"]').first.fill(email)
    page.locator('input[name="password"]').fill(password)
    page.get_by_role("button", name="Log in securely").click()
    try:
        page.wait_for_url(lambda url: urlsplit(url).path == "/ai-guide" and urlsplit(url).netloc == host,
                          wait_until="domcontentloaded", timeout=28000)
    except BrowserError:
        route = urlsplit(page.url).path
        print("STAGING_ASSISTANT_SIGN_IN_REDIRECT_FAILED", route if route in
              {"/login", "/dashboard", "/ai-guide", "/verify-email", "/errors/429"} else "other",
              statuses[-8:], flush=True)
        raise
    assert any(c["secure"] and c["name"].startswith("sb-") and "auth-token" in c["name"]
               for c in page.context.cookies(origin))
    print("STAGING_ASSISTANT_SIGN_IN_AND_RETURN_ROUTE_OK", flush=True)


def check_browser(owner, visitor):
    question = f"Where can I browse Amaris Mathematics Academy courses? QA {secrets.token_hex(4)}"
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=os.environ.get("CHROME"))
        try:
            with browser.new_context(viewport={"width": 390, "height": 844}) as ctx:
                page = ctx.new_page()
                page.goto(ORIGINS[0] + GUIDE, wait_until="domcontentloaded")
                expect(page.get_by_role("heading", name="Sign in to Amaris Assistant")).to_be_visible()
                assert ctx.request.get(ORIGINS[0] + API).status == 401
                print("STAGING_ASSISTANT_ANONYMOUS_GATE_OK", flush=True)
                sign_in(page, ORIGINS[0], owner)
                dialog = page.get_by_role("dialog", name="Amaris Assistant")
                expect(dialog.get_by_role("heading", name="Set up your private chat")).to_be_visible()
                print("STAGING_ASSISTANT_ONBOARDING_OPENED", flush=True)
                expect(dialog.get_by_label("Verified email")).to_have_value(owner[1])
                dialog.get_by_label("First name").fill("Staging")
                dialog.get_by_label("Surname").fill("Student")
                dialog.get_by_label("Are you South African?").select_option("yes")
                dialog.get_by_label("Province").select_option("Gauteng")
                print("STAGING_ASSISTANT_ONBOARDING_FIELDS_FILLED", flush=True)
                dialog.get_by_text("I accept the Terms of Use", exact=False).locator("..").get_by_role("checkbox").check()
                dialog.get_by_label("I accept the AI disclaimer above.").check()
                print("STAGING_ASSISTANT_ONBOARDING_CONSENT_BOXES_CHECKED", flush=True)
                with page.expect_response(
                    lambda res: urlsplit(res.url).path == API and res.request.method == "POST"
                    and urlsplit(res.url).query == "action=onboarding", timeout=25000,
                ) as onboarding:
                    dialog.get_by_role("button", name="Continue to Amaris Assistant").click()
                res = onboarding.value
                markers = []
                if res.status != 200:
                    body = res.text().lower()[:5000]
                    markers = [word for word in ("open amaris assistant from the academy website", "csrf", "origin",
                                                 "forbidden", "verify your email", "temporarily unavailable")
                               if word in body]
                print("STAGING_ASSISTANT_ONBOARDING_API_RESULT", res.status, markers, flush=True)
                assert res.status == 200
                dialog.get_by_role("button", name="Chat assistant").click()
                print("STAGING_ASSISTANT_ONBOARDING_SAVED", flush=True)
                dialog.get_by_role("textbox", name="Ask Amaris Assistant").fill(question)
                with page.expect_response(
                    lambda res: urlsplit(res.url).path == API
                    and res.request.method == "POST", timeout=26000,
                ) as received:
                    dialog.get_by_role("button", name="Send question").click()
                assert received.value.status == 200, received.value.status
                expected = received.value.json()["turn"]
                assert expected["question"] == question and expected["answer"].strip()
                expect(dialog.get_by_text(question, exact=True)).to_be_visible()
                response = ctx.request.get(ORIGINS[0] + API)
                assert response.status == 200 and response.headers["cache-control"] == "private, no-store"
                assert response.json()["turns"] == [expected]
                assert (response.json()["first_name"], response.json()["surname"]) == ("Staging", "Student")
                print("LIVE_STAGING_MOBILE_ONBOARDING_AND_CHAT_SAVED", flush=True)
            with browser.new_context(viewport={"width": 1440, "height": 900}) as ctx:
                page = ctx.new_page()
                sign_in(page, ORIGINS[1], owner)
                expect(page.get_by_text(question, exact=True)).to_be_visible()
                saved = ctx.request.get(ORIGINS[1] + API).json()
                assert saved["turns"] == [expected]
                assert (saved["first_name"], saved["surname"]) == ("Staging", "Student")
                print("LIVE_STAGING_DESKTOP_CHAT_RESUMED_IN_NEW_SIGN_IN", flush=True)
            with browser.new_context(viewport={"width": 390, "height": 844}) as ctx:
                page = ctx.new_page()
                sign_in(page, ORIGINS[1], visitor)
                expect(page.get_by_role("heading", name="Set up your private chat")).to_be_visible()
                assert ctx.request.get(ORIGINS[1] + API).json()["turns"] == []
                expect(page.get_by_text(question, exact=True)).to_have_count(0)
                print("LIVE_STAGING_SECOND_ACCOUNT_HISTORY_ISOLATED", flush=True)
        finally:
            browser.close()


def cleanup(users, admin, operator):
    errors = []
    for user_id, email, _ in users:
        assert email.startswith("assistant-release-") and email.endswith("@amaris-staging.invalid")
        assert "'" not in email and str(UUID(user_id)) == user_id
        predicate = f"owner_id = '{user_id}'::uuid AND email = '{email}'"
        statements = (
            "BEGIN; DELETE FROM amaris_assistant.assistant_history_assistantturn WHERE profile_id IN "
            f"(SELECT owner_id FROM amaris_assistant.assistant_history_assistantprofile WHERE {predicate}); "
            f"DELETE FROM amaris_assistant.assistant_history_assistantprofile WHERE {predicate}; COMMIT;"
        )
        try:
            query(MANAGEMENT + "/database/query", "POST", operator, {200, 201},
                  {"query": statements, "read_only": False})
        except (RuntimeError, OSError, ValueError, AssertionError) as exc:
            errors.append(type(exc).__name__)
        try:
            query(AUTH + "/admin/users/" + user_id, "DELETE", admin, {200, 204})
        except (RuntimeError, OSError, ValueError, AssertionError) as exc:
            errors.append(type(exc).__name__)
    if errors:
        raise RuntimeError("Staging synthetic cleanup needs attention") from None
    print("STAGING_ASSISTANT_SYNTHETIC_USERS_AND_HISTORY_REMOVED", flush=True)


def main():
    operator = {"Authorization": "Bearer " + os.environ["SUPABASE_ACCESS_TOKEN"]}
    schema = query(MANAGEMENT + "/database/query", "POST", operator, {200, 201}, {
        "query": "SELECT to_regclass('amaris_assistant.assistant_history_assistantprofile') IS NOT NULL "
                 "AND to_regclass('amaris_assistant.assistant_history_assistantturn') IS NOT NULL AS ready",
        "read_only": True,
    })
    assert schema == [{"ready": True}], "Dedicated staging history tables unavailable; no accounts created"
    api_keys = query(MANAGEMENT + "/api-keys?reveal=true", "GET", operator, {200})
    key, = [row["api_key"] for row in api_keys
            if row.get("name") == "service_role" and row.get("api_key", "").startswith("eyJ")]
    admin = {"apikey": key, "Authorization": "Bearer " + key}
    users = []
    try:
        for label in ("owner", "visitor"):
            users.append(create_user(admin, label))
        print("STAGING_ASSISTANT_SYNTHETIC_USERS_CREATED", flush=True)
        key = os.environ.get("QA_PUBLIC_KEY")
        if key:
            for _, email, password in users:
                query(AUTH + "/token?grant_type=password", "POST", {"apikey": key}, {200},
                      {"email": email, "password": password})
            print("STAGING_ASSISTANT_AUTH_PROVIDER_ACCEPTED_BOTH_TEST_USERS", flush=True)
        check_browser(*users)
    finally:
        cleanup(users, admin, operator)


if __name__ == "__main__":
    try:
        main()
    except (BrowserError, RuntimeError, OSError, ValueError, KeyError, AssertionError) as failure:
        raise SystemExit("Staging browser check stopped: " + type(failure).__name__) from None
