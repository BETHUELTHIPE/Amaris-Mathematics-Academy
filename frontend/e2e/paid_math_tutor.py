"""Synthetic browser fixture; no live student, provider call, or payment."""
import base64
import io
import math
import re
import struct
import wave
from urllib.parse import urlsplit

from playwright.sync_api import sync_playwright


# 0.7 seconds of a locally generated synthetic tone, not a real voice.
def main():
    mp3 = base64.b64decode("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")
    pcm = b"".join(struct.pack("<h", int(1500 * math.sin(2 * math.pi * i * 440 / 24000)))
                   for i in range(16800))
    fixture = io.BytesIO()
    with wave.open(fixture, "wb") as audio:
        audio.setnchannels(1)
        audio.setsampwidth(2)
        audio.setframerate(24000)
        audio.writeframes(pcm)
    wav = fixture.getvalue()
    payload = {
        "status": "solved", "question": "Solve 2x + 3 = 11",
        "steps": [
            {"title": "Subtract 3", "explanation": "Subtract three from both sides.", "latex": "2x=8",
             "board": "2x = 8", "narration": "Subtract three from both sides."},
            {"title": "Divide by 2", "explanation": "Divide both sides by two.", "latex": "x=4",
             "board": "x = 4", "narration": "Divide both sides by two."},
        ],
        "answer": "x is four.", "answer_latex": "x=4", "check": "2(4) + 3 = 11.",
        "solution_token": "synthetic-owner-bound-fixture",
        "related_references": [
            {"edition": "fixture", "title": "Mathematics Grade 12 fixture",
             "section": "functions",
             "url": "https://www.siyavula.com/downloads/books/maths/Gr12_Mathematics_Learner_Eng_CC-BY.epub"},
            {"edition": "untested", "title": "Unverified site never shown",
             "url": "https://example.test/downloads/books/maths/Fixture_CC-BY.epub"},
        ],
    }
    image = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+aA6sAAAAASUVORK5CYII=")
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True)
        for width, height in ((320, 740), (1440, 950)):
            requested = []
            mime, clip = ("audio/wav", wav) if width == 320 else ("audio/mpeg", mp3)
            source_id = "10000000-0000-4000-8000-000000000001"
            lesson_id = "10000000-0000-4000-8000-000000000002"
            generation_id = "10000000-0000-4000-8000-000000000003"
            chip = "0 of 5 new video lessons left today."
            uploaded = {source_id: b"", lesson_id: b""}
            records = {}
            context = browser.new_context(viewport={"width": width, "height": height}, reduced_motion="reduce")
            page = context.new_page()
            page.set_default_timeout(30_000)

            def solve(route):
                request = route.request
                body = request.post_data_json
                assert request.method == "POST"
                assert body["asset"] == source_id
                assert uploaded[source_id] == image
                assert body["grade"] == "grade-12"
                assert body["reference_subject"] == "mathematics"
                assert body["reference_language"] == "en"
                route.fulfill(json=payload)

            def allocate(route):
                assert route.request.post_data_json["solution_token"] == payload["solution_token"]
                route.fulfill(status=201, json={"generation_id":generation_id, "videos_limit":5, "videos_remaining":0,
                                                "videos_reset_at":"2100-01-01T00:00:00+02:00"})

            def narrate(route):
                request = route.request.post_data_json
                assert request["solution_token"] == payload["solution_token"]
                assert request["generation_id"] == generation_id
                requested.append(request["step"])
                route.fulfill(content_type=mime, body=clip)

            def vault(route):
                path = urlsplit(route.request.url).path.split("/vault")[1].rstrip("/")
                if not path:
                    if route.request.method == "GET":
                        route.fulfill(json={"items": [records[lesson_id]] if uploaded[lesson_id] else [], "next_offset": None})
                        return
                    data = route.request.post_data_json
                    aid = lesson_id if data["kind"] == "lesson" else source_id
                    if aid == lesson_id:
                        assert data["solution_token"] == payload["solution_token"]
                        assert data["generation_id"] == generation_id
                    records[aid] = {**data, "id": aid, "created_at": "2026-12-11T21:00:00Z", "part_size": 5 * 1024 * 1024}
                    route.fulfill(status=201, json=records[aid])
                elif "/parts/" in path:
                    aid = path.split("/")[1]
                    uploaded[aid] += route.request.post_data_buffer
                    route.fulfill(status=204)
                elif path.endswith("/finish"):
                    aid = path.split("/")[1]
                    assert len(uploaded[aid]) == records[aid]["size"]
                    route.fulfill(json=records[aid])
                else:
                    assert path == "/" + lesson_id + "/watch"
                    route.fulfill(body=uploaded[lesson_id], content_type=records[lesson_id]["mime"],
                                  headers={"Accept-Ranges":"bytes","Cache-Control":"private, no-store"})

            page.route("**/dashboard/ai-math-tutor/solve", solve)
            page.route("**/dashboard/ai-math-tutor/generation", allocate)
            page.route("**/dashboard/ai-math-tutor/narration", narrate)
            page.route(re.compile(r"/dashboard/ai-math-tutor/vault(?:/|\?|$)"), vault)
            response = page.goto("http://127.0.0.1:3000/dashboard/ai-math-tutor", wait_until="domcontentloaded")
            assert response.status == 200
            page.get_by_role("heading", name="What are you working on?").wait_for()
            page.locator('[data-ready="true"]').wait_for()
            page.get_by_role("region", name="What are you working on?").get_by_label("Grade or level").select_option("grade-12")
            page.get_by_label("Topic", exact=True).fill("Quadratic functions")
            page.get_by_label("CAPS textbook references", exact=False).select_option("mathematics")
            select = page.get_by_label("Upload handwritten work, a photo or a PDF")
            select.set_input_files({"name":"handwritten-fixture.png", "mimeType":"image/png", "buffer":image})
            page.get_by_role("button", name="Solve step by step").click()
            final_answer = page.get_by_role("heading", name="Final answer")
            failure = page.locator('[data-ready="true"] > p[role="alert"]')
            final_answer.or_(failure).first.wait_for()
            assert final_answer.is_visible(), failure.inner_text() if failure.count() else "Missing solution"
            assert page.get_by_text("x is four.").is_visible()
            assert page.get_by_role("link", name="Mathematics Grade 12 fixture").is_visible()
            assert page.get_by_role("link", name="CC BY 3.0").is_visible()
            assert page.get_by_text("Unverified site never shown").count() == 0
            assert page.locator(".katex math").count() == 3
            page.get_by_role("button", name="Create and save narrated lesson").click()
            player = page.locator("video")
            player.or_(failure).first.wait_for()
            assert player.is_visible(), (failure.inner_text() if failure.count() else "") or "Missing player"
            page.wait_for_function("document.querySelector('video')?.readyState >= 2")
            assert requested == [1, 2]
            assert uploaded[lesson_id]
            assert page.get_by_role("button", name="Daily video limit reached").is_disabled()
            assert page.get_by_text(chip, exact=False).is_visible()
            assert page.get_by_role("button", name="Watch privately").is_enabled()
            assert player.get_attribute("src") == f"/dashboard/ai-math-tutor/vault/{lesson_id}/watch"
            assert "nodownload" in player.get_attribute("controlslist")
            assert page.get_by_role("link", name="Download lesson", exact=True).count() == 0
            assert page.get_by_role("heading", name="Grade 12", exact=True).is_visible()
            assert page.get_by_role("heading", name="Quadratic functions", exact=True).is_visible()
            assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1")
            print(f"PASS {width}px {mime} narration, private upload, typeset maths, saved video and authenticated-route playback UI")
            context.close()
        browser.close()


if __name__ == "__main__":
    main()
