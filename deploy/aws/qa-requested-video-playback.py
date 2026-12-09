"""Test private requested video through real browser, Next and Django."""
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import runpy
from playwright.sync_api import expect, sync_playwright

base = Path(__file__).with_name("qa-student-dashboard-e2e.py")
qa = runpy.run_path(str(base))
data = json.loads(Path(os.environ["QA_DATA_FILE"]).read_text())

with sync_playwright() as p:
    browser = p.chromium.launch()
    owner = browser.new_context(viewport={"width":390, "height":844})
    other = browser.new_context()
    visitor = browser.new_context()
    qa["login"](owner, "OWNER")
    qa["login"](other, "OTHER")
    page = owner.new_page()
    qa["go"](page, "/dashboard")
    page.locator("#requested-videos").get_by_role("link", name=re.compile(data["ready_topic"])).click()
    expect(page.get_by_role("heading", name="Your requested video is ready.")).to_be_visible()
    movie = page.locator("video")
    expect(movie).to_be_visible()
    path = movie.locator("source").get_attribute("src")
    assert path.startswith("/request-a-video/video?reference=")
    full = qa["SITE"] + path
    response = page.request.get(full, max_redirects=0)
    assert response.status == 200, f"Owner playback HTTP {response.status}"
    assert response.headers.get("content-type") == "video/mp4"
    assert response.headers.get("cache-control") == "private, no-store"
    assert sha256(response.body()).hexdigest() == data["video_sha256"]
    print("PASS: candidate proxy returned the exact authenticated MP4 bytes.", flush=True)
    movie.evaluate("(video) => {video.muted=true; return Promise.race([video.play(),new Promise((_, reject)=>setTimeout(()=>reject(Error(\"Playback timeout\")),12000))])}")
    page.wait_for_function("document.querySelector('video').currentTime > 0.25", timeout=15000)
    assert visitor.request.get(full, max_redirects=0).status == 307
    assert other.request.get(full, max_redirects=0).status in (403, 404)
    for reference in (data["video"], data["unpaid_video"]):
        assert page.request.get(qa["SITE"] + "/request-a-video/video?reference=" + reference, max_redirects=0).status == 404
    print("PASS: browser played the exact private MP4 for its paid owner; another signed-in student, visitor, queued and unpaid access were denied.", flush=True)
    browser.close()
