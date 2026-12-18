"""Send one synthetic question to the real provider through the browser and isolated Django."""
import os
from http.server import ThreadingHTTPServer
from threading import Thread

import django
from playwright.sync_api import expect, sync_playwright
from student_dashboard_speed import AUTH_PORT, CURRENT, FixtureServer, signed_context

QUESTION = "I forgot my password. Where is the password reset page?"
API = "/api/assistant"


def main():
    django.setup()
    from content.services.assistant import answer_published_website_question

    assert answer_published_website_question(QUESTION) is None
    auth = ThreadingHTTPServer(("127.0.0.1", AUTH_PORT), FixtureServer)
    Thread(target=auth.serve_forever, daemon=True).start()
    try:
        with sync_playwright() as pw:
            browser = pw.chromium.launch(executable_path=os.getenv("CHROME") or None, args=["--no-sandbox"])
            with signed_context(browser, CURRENT, 390, 844) as ctx:
                page = ctx.new_page()
                page.goto(CURRENT + "/ai-guide?assistant=open")
                expect(page.get_by_text("Welcome back, Avery Example.", exact=True)).to_be_in_viewport()
                page.get_by_role("textbox", name="Ask Amaris Assistant").fill(QUESTION)
                with page.expect_response(
                    lambda response: response.url.rstrip("/").endswith(API) and response.request.method == "POST",
                    timeout=24000,
                ) as result:
                    page.get_by_role("button", name="Send question").click()
                print("ISOLATED_REAL_PROVIDER_ASSISTANT_HTTP", result.value.status)
                assert result.value.status == 200, "Real provider path did not return a successful reply"
                saved = result.value.json()["turn"]
                assert saved["question"] == QUESTION and "/forgot-password" in saved["answer"]
                assert saved in ctx.request.get(CURRENT + API).json()["turns"]
        print("REAL_PROVIDER_ANSWER_GROUNDED_AND_SAVED_WITHOUT_WEBSITE_FALLBACK")
    finally:
        auth.shutdown()
        auth.server_close()


if __name__ == "__main__":
    main()
