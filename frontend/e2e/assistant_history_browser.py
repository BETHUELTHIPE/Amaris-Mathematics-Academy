"""Private assistant browser smoke with fixture Auth, real Django and isolated PostgreSQL.

Run the AWS Node frontend plus Django against a freshly migrated QA database.
Point both apps' Supabase URL to the local fixture and leave OpenAI disabled.
"""
import os
from urllib.parse import urlsplit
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
    from content.models import Course, CourseCategory

    try:
        category = CourseCategory.objects.create(name="QA catalogue", slug="qa-catalogue")
        for level, curriculum, slug, title in (
            ("Grade 11", "CAPS", "qa-grade11", "QA Grade 11 Algebra"),
            ("Grade 11", "IEB", "qa-grade11-ieb", "QA Grade 11 IEB Algebra"),
            ("Grade 12", "CAPS", "qa-grade12", "QA Grade 12 Calculus"),
        ):
            Course.objects.create(category=category, title=title, slug=slug, academic_level=level,
                                  curriculum=curriculum, status=Course.Status.PUBLISHED, price=100)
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
    question = f"Which courses are offered? QA {uuid4().hex[:8]}"
    try:
        with sync_playwright() as pw:
            browser = pw.chromium.launch(executable_path=os.getenv("CHROME") or None, args=["--no-sandbox"])
            for session in ("anonymous", "unverified"):
                with signed_context(browser, CURRENT, 320, 720, signed=session != "anonymous", who=session) as ctx:
                    page = ctx.new_page()
                    page.goto(CURRENT + GUIDE)
                    expect(page.get_by_role("heading", name="Sign in to Amaris Assistant")).to_be_visible()
                    assert ctx.request.get(CURRENT + API).status == 401
                    expect(page.get_by_role("navigation", name="Student actions")).to_have_count(0)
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

                # With OpenAI disabled, typed requests still produce only the matching fixed link.
                cases = (
                    ("Book an online session", "Book online class", "/book-online-live-class",
                     "Choose your programme, topic and tutor time."),
                    ("Please request a video for Algebra", "Request a video", "/request-a-video",
                     "Send the exact mathematics work you want explained."),
                    ("I want to buy a course", "Buy a course", "/courses", "Find your mathematics pathway."),
                )
                for message, label, route, _ in cases:
                    composer.fill(message)
                    page.get_by_role("button", name="Send question").click()
                    expect(page.get_by_role("navigation", name="Suggested next steps").last
                           .get_by_role("link", name=label)).to_have_attribute("href", route)
                page.set_viewport_size({"width": 390, "height": 844})
                for search in ("All courses from Grade 11", "All topics from Grade 11"):
                    composer.fill(search)
                    page.get_by_role("button", name="Send question").click()
                    expect(page.get_by_text(search, exact=True)).to_be_visible()
                expect(page.get_by_role("link", name="QA Grade 11 Algebra (CAPS, Grade 11)")).to_have_attribute(
                    "href", "/courses/qa-grade11"
                )
                expect(page.get_by_role("link", name="QA Grade 11 IEB Algebra (IEB, Grade 11)")).to_be_visible()
                expect(page.get_by_role("link", name="QA Grade 12 Calculus", exact=False)).to_have_count(0)
                expect(page.get_by_text("Quadratic number patterns", exact=True)).to_be_visible()
                expect(page.get_by_text("Tax and deductions", exact=True)).to_be_visible()
                expect(page.get_by_text("Counting principles and probability", exact=True)).to_have_count(0)
                page.reload()
                expect(page.get_by_text("Quadratic number patterns", exact=True)).to_be_visible()
                mutations = []
                page.on("request", lambda req: mutations.append(req.url) if req.method == "POST" else None)
                page.set_viewport_size({"width": 390, "height": 844})
                for _, label, route, heading in cases:
                    page.goto(CURRENT + GUIDE)
                    actions = page.get_by_role("navigation", name="Student actions")
                    expect(actions).to_be_in_viewport()
                    assert actions.evaluate("(el) => el.scrollWidth <= el.clientWidth")
                    expect(actions.get_by_role("link")).to_have_count(3)
                    actions.get_by_role("link", name=label).click()
                    page.wait_for_url(lambda url: urlsplit(url).path == route)
                    expect(page.get_by_role("heading", name=heading)).to_be_visible()
                assert not mutations, "Navigation must not submit orders or payments"
                print("ASSISTANT_BOOKING_VIDEO_AND_COURSE_ACTIONS_OPEN_VERIFIED_WORKFLOWS_WITHOUT_MUTATIONS")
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
