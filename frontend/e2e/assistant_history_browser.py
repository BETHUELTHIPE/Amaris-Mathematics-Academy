"""Private assistant browser smoke with fixture Auth, real Django and isolated PostgreSQL.

Run the AWS Node frontend plus Django against a freshly migrated QA database.
Point both apps' Supabase URL to the local fixture and leave OpenAI disabled.
"""
import os
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from http.server import ThreadingHTTPServer
from threading import Thread
from uuid import uuid4

from playwright.sync_api import expect, sync_playwright

from student_dashboard_speed import AUTH_PORT, CURRENT, FixtureServer, signed_context

API = "/api/assistant/"
GUIDE = "/ai-guide?assistant=open"


def age_chat_fixture(request_id, question):
    import django
    from django.db import connections
    from django.utils import timezone

    django.setup()
    from assistant_history.models import AssistantTurn

    try:
        old = AssistantTurn.objects.get(request_id=request_id, question=question)
        assert AssistantTurn.objects.filter(pk=old.pk).update(
            created_at=timezone.now() - timedelta(days=430)
        ) == 1
        AssistantTurn.objects.bulk_create([
            AssistantTurn(profile_id=old.profile_id, request_id=uuid4(), question=f"Recent fixture {i}",
                          answer="Synthetic pagination fixture")
            for i in range(35)
        ])
    finally:
        connections.close_all()


def main():
    auth = ThreadingHTTPServer(("127.0.0.1", AUTH_PORT), FixtureServer)
    Thread(target=auth.serve_forever, daemon=True).start()
    question = f"Where do I browse courses? QA {uuid4().hex[:8]}"
    try:
        with sync_playwright() as pw:
            browser = pw.chromium.launch(executable_path=os.getenv("CHROME") or None, args=["--no-sandbox"])
            for session in ("anonymous", "unverified"):
                with signed_context(browser, CURRENT, 320, 720, signed=session != "anonymous", who=session) as ctx:
                    page = ctx.new_page()
                    page.goto(CURRENT + GUIDE)
                    expect(page.get_by_role("heading", name="Sign in to Amaris Assistant")).to_be_visible()
                    assert ctx.request.get(CURRENT + API).status == 401
                    expect(page.get_by_role("link", name="Sign in", exact=True)).to_have_attribute(
                        "href", "/login?next=%2Fai-guide%3Fassistant%3Dopen"
                    )
            with signed_context(browser, CURRENT, 320, 720) as ctx:
                page = ctx.new_page()
                page.goto(CURRENT + GUIDE)
                dialog = page.get_by_role("dialog", name="Amaris Assistant")
                expect(dialog.get_by_role("heading", name="Set up your private chat")).to_be_visible()
                expect(dialog.get_by_label("Verified email")).to_have_value("owner@example.test")
                assert dialog.evaluate("(el) => el.getBoundingClientRect().right <= innerWidth")
                assert ctx.request.post(CURRENT + API, headers={"Origin": "http://unrelated.example.test"},
                                        data={"message": question, "request_id": str(uuid4())}).status == 403
                assert ctx.request.post(CURRENT + API, headers={"Origin": CURRENT},
                                        data={"message": question, "request_id": str(uuid4())}).status == 403
                dialog.get_by_label("First name").fill("Avery")
                dialog.get_by_label("Surname").fill("Example")
                dialog.get_by_label("Are you South African?").select_option("yes")
                expect(dialog.get_by_label("Province")).to_be_visible()
                dialog.get_by_label("Province").select_option("Gauteng")
                dialog.get_by_text("I accept the Terms of Use", exact=False).locator("..").get_by_role("checkbox").check()
                dialog.get_by_role("button", name="Continue to Amaris Assistant").click()
                expect(dialog.get_by_role("heading", name="Set up your private chat")).to_be_visible()
                dialog.get_by_label("I accept the AI disclaimer above.").check()
                dialog.get_by_role("button", name="Continue to Amaris Assistant").click()
                dialog.get_by_role("button", name="Chat assistant").click()
                dialog.get_by_role("textbox", name="Ask Amaris Assistant").fill(question)
                dialog.get_by_role("button", name="Send question").click()
                expect(dialog.get_by_text(question, exact=True)).to_be_visible()
                expect(dialog.get_by_text("To choose a course, visit /courses", exact=False)).to_be_visible()
                saved = ctx.request.get(CURRENT + API)
                assert saved.headers["cache-control"] == "private, no-store"
                assert saved.json()["province"] == "Gauteng"
                saved_turns = saved.json()["turns"]
                assert [turn["question"] for turn in saved_turns] == [question]
            # The sync browser owns an event loop; use a separate thread for fixture database work.
            with ThreadPoolExecutor(max_workers=1) as pool:
                pool.submit(age_chat_fixture, saved_turns[0]["id"], question).result(timeout=15)
            with signed_context(browser, CURRENT, 1440, 900) as ctx:
                page = ctx.new_page()
                page.goto(CURRENT + GUIDE)
                expect(page.get_by_text("Welcome back, Avery Example.", exact=True)).to_be_in_viewport()
                expect(page.get_by_text(question, exact=True)).to_have_count(0)
                page.get_by_role("button", name="Load older messages").click()
                expect(page.get_by_text(question, exact=True)).to_be_visible()
                composer = page.get_by_role("textbox", name="Ask Amaris Assistant")
                expect(composer).to_be_visible()
                composer.fill("What did we discuss about courses last time?")
                page.get_by_role("button", name="Send question").click()
                expect(page.get_by_text(f"You asked: {question}", exact=False)).to_be_visible()
                composer.fill("What is my name?")
                page.get_by_role("button", name="Send question").click()
                expect(page.get_by_text("Your Amaris Assistant profile says your name is Avery Example.",
                                        exact=True)).to_be_visible()
            with signed_context(browser, CURRENT, 390, 844, who="other") as ctx:
                page = ctx.new_page()
                page.goto(CURRENT + GUIDE)
                expect(page.get_by_role("heading", name="Set up your private chat")).to_be_visible()
                page.get_by_label("Are you South African?").select_option("no")
                expect(page.get_by_label("Province")).to_have_count(0)
                expect(page.get_by_text(question, exact=True)).to_have_count(0)
                assert ctx.request.get(CURRENT + API).json()["turns"] == []
                expect(page.get_by_text("Welcome back, Avery Example.", exact=True)).to_have_count(0)
            print("PASS: mobile onboarding, province, both acceptances, verified account, CSRF guard, PostgreSQL chat resume in a new browser, and second-account isolation.")
    finally:
        auth.shutdown()
        auth.server_close()


if __name__ == "__main__":
    main()
