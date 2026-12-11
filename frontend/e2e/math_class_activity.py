"""Synthetic mobile/desktop walkthrough for timed classroom practice."""
import os
import re
from datetime import datetime, timedelta, timezone
from playwright.sync_api import sync_playwright

BASE = "http://127.0.0.1:3000/dashboard/ai-math-tutor"
ACTIVITY = "10000000-0000-4000-8000-000000000024"
PHOTO = "10000000-0000-4000-8000-000000000025"


def main():
    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True, executable_path=os.getenv('CHROMIUM_EXECUTABLE'))
        for width in (320, 1440):
            page = browser.new_page(viewport={"width": width, "height": 900}, reduced_motion="reduce")
            created = {}
            now = datetime.now(timezone.utc)

            def route_activity(route):
                tail = route.request.url.split("/activities")[-1].rstrip("/")
                if not tail and route.request.method == "GET":
                    route.fulfill(json={"options": {"caps-mathematics": {"7": ["number-patterns"]}},
                                       "history": [created] if created else [], "limit": 5,
                                       "remaining": 4 if created else 5, "reset_at": "2100-01-01T00:00+02:00"})
                elif not tail:
                    request = route.request.post_data_json
                    assert (request["track"], request["level"], request["topic"]) == ("caps-mathematics", "7", "number-patterns")
                    assert request["attempt"]
                    created.update(id=ACTIVITY, track=request["track"], level=request["level"],
                                   topic=request["topic"], questions=[{"number": 1, "question": "Find term 5: 1, 4, 7, …"}],
                                   started_at=now.isoformat(), deadline_at=(now + timedelta(minutes=12)).isoformat(),
                                   status="open", earned_marks=None, possible_marks=5, passed=None)
                    route.fulfill(status=201, json=created)
                elif tail == "/mark":
                    assert route.request.post_data_json == {"activity": ACTIVITY, "photo": PHOTO}
                    created.update(status="final", earned_marks=3, passed=False)
                    route.fulfill(json=created)
                elif tail == "/corrections":
                    assert route.request.post_data_json == {"activity": ACTIVITY}
                    route.fulfill(json={"mistakes": [{"number": 1, "question": "Find term 5: 1, 4, 7, …",
                                      "answer": 13, "submitted": 16, "steps": ["The common difference is 3.", "Use 1 + (5 − 1) × 3 = 13."]}],
                                      "solution_token": "synthetic-correction-token"})
                else:
                    route.abort()

            def route_vault(route):
                assert route.request.post_data_json["kind"] == "source"
                route.fulfill(status=201, json={"id": PHOTO, "storage_status": "ready"})

            page.route(re.compile(r"/ai-math-tutor/activities(?:$|/)"), route_activity)
            page.route("**/ai-math-tutor/vault", route_vault)
            assert page.goto(BASE, wait_until="domcontentloaded").status == 200
            page.get_by_label("Which subject are you studying?").select_option("caps-mathematics")
            page.get_by_label("What grade or level are you in?").select_option("7")
            page.get_by_label("Which topic are we practising?").select_option("number-patterns")
            page.get_by_role("button", name="Start timed activity").click()
            page.get_by_text("Find term 5: 1, 4, 7, …", exact=True).wait_for()
            page.get_by_label("Upload your handwritten activity").set_input_files({
                "name": "notebook.png", "mimeType": "image/png", "buffer": b"synthetic screenshot fixture",
            })
            page.get_by_role("button", name="Submit photo for marking").click()
            page.get_by_role("heading", name="Your score: 3/5").wait_for()
            assert not page.get_by_text("The common difference is 3.").is_visible()
            page.get_by_role("button", name="Now let’s do the corrections").click()
            page.get_by_text("The common difference is 3.").wait_for()
            assert page.get_by_role("link", name="Download your marked PDF").get_attribute("href").endswith(ACTIVITY + "/pdf")
            assert page.get_by_role("button", name="Try different questions on this topic").is_enabled()
            page.get_by_role("button", name="Explain where I made mistakes").click()
            page.get_by_role("heading", name="Let’s clear up these mistakes").wait_for()
            assert page.get_by_role("button", name="Create and save narrated lesson").is_enabled()
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            print(f"PASS {width}px: subject/grade selection, timer, photo, score, corrections, PDF link and missed-question video entry.")
            page.close()
        browser.close()


if __name__ == "__main__":
    main()
