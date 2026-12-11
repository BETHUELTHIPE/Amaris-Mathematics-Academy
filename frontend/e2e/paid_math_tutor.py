"""Synthetic browser fixture; no live student, provider call, or payment."""
import base64

from playwright.sync_api import sync_playwright


# 0.7 seconds of a locally generated synthetic tone, not a real voice.
def main():
    mp3 = base64.b64decode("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")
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
    }
    image = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+aA6sAAAAASUVORK5CYII=")
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True)
        for width, height in ((320, 740), (1440, 950)):
            requested = []
            context = browser.new_context(viewport={"width": width, "height": height}, reduced_motion="reduce")
            page = context.new_page()
            page.set_default_timeout(30_000)

            def solve(route):
                request = route.request
                assert request.method == "POST"
                assert "multipart/form-data" in request.headers["content-type"]
                assert b"handwritten-fixture.png" in request.post_data_buffer
                route.fulfill(json=payload)

            def narrate(route):
                request = route.request.post_data_json
                assert request["solution_token"] == payload["solution_token"]
                requested.append(request["step"])
                route.fulfill(content_type="audio/mpeg", body=mp3)

            page.route("**/dashboard/ai-math-tutor/solve", solve)
            page.route("**/dashboard/ai-math-tutor/narration", narrate)
            response = page.goto("http://127.0.0.1:3000/dashboard/ai-math-tutor", wait_until="domcontentloaded")
            assert response.status == 200
            page.get_by_role("heading", name="What are you working on?").wait_for()
            page.locator('[data-ready="true"]').wait_for()
            select = page.get_by_label("Upload handwritten work, a photo or a PDF")
            select.set_input_files({"name":"handwritten-fixture.png", "mimeType":"image/png", "buffer":image})
            page.get_by_role("button", name="Solve step by step").click()
            final_answer = page.get_by_role("heading", name="Final answer")
            failure = page.locator('[data-ready="true"] > p[role="alert"]')
            final_answer.or_(failure).first.wait_for()
            assert final_answer.is_visible(), failure.inner_text() if failure.count() else "Missing solution"
            assert page.get_by_text("x is four.").is_visible()
            assert page.locator(".katex math").count() == 3
            page.get_by_role("button", name="Create narrated lesson video").click()
            player = page.locator("video")
            player.or_(failure).first.wait_for()
            assert player.is_visible(), (failure.inner_text() if failure.count() else "") or "Missing player"
            page.wait_for_function("document.querySelector('video')?.readyState >= 2")
            assert requested == [1, 2]
            assert player.locator("track[kind=captions]").count() == 1
            assert page.get_by_role("link", name="Download lesson", exact=True).get_attribute("download").endswith((".mp4", ".webm"))
            assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1")
            print(f"PASS {width}px upload control, typeset maths, ordered narration requests and playable recorded video")
            context.close()
        browser.close()


if __name__ == "__main__":
    main()
