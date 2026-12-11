"""Synthetic browser fixture; no live student, provider call, or payment."""
import base64
import io
import math
import struct
import subprocess
import wave

from playwright.sync_api import sync_playwright


def make_voice_fixture():
    stream = io.BytesIO()
    with wave.open(stream, "wb") as out:
        out.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
        out.writeframes(b"".join(struct.pack("<h", int(600 * math.sin(i / 20))) for i in range(11500)))
    return subprocess.run(
        ["ffmpeg", "-hide_banner", "-loglevel", "error", "-f", "wav", "-i", "pipe:0",
         "-f", "mp3", "pipe:1"], input=stream.getvalue(), capture_output=True, check=True,
    ).stdout


def main():
    mp3 = make_voice_fixture()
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
            select = page.get_by_label("Upload handwritten work, a photo or a PDF")
            select.set_input_files({"name":"handwritten-fixture.png", "mimeType":"image/png", "buffer":image})
            page.get_by_role("button", name="Solve step by step").click()
            page.get_by_role("heading", name="Final answer").wait_for()
            assert page.get_by_text("x is four.").is_visible()
            assert page.locator(".katex math").count() == 3
            page.get_by_role("button", name="Create narrated lesson video").click()
            player = page.locator("video")
            player.wait_for()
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
