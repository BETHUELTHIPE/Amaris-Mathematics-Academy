"""Isolated tutor workflow and latency comparison. No AWS, financial or email operations."""
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
from statistics import median
import sys
from threading import Lock, Thread
import time
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

from playwright.sync_api import expect, sync_playwright

from student_dashboard_speed import AUTH_ORIGIN, AUTH_PORT, CURRENT, SESSIONS, FixtureServer, layout_fits, signed_context

BASELINE = os.environ.get("TUTOR_BASELINE", "http://127.0.0.1:3001")
PRIVATE = "/api/v1/tutor/"
CALLS = Counter()
LOCK = Lock()
DELAY = float(os.environ.get("TUTOR_FIXTURE_API_DELAY", "0.5"))
NAME = "Tutor Performance Fixture"
VIDEO = "Private tutor video fixture"
CONTRACT = "Private practice employment agreement"
CELL = "+27820000001"
BACKEND = int(os.environ.get("TUTOR_DJANGO_PORT", "8001"))


class LocalProxy(BaseHTTPRequestHandler):
    """Forward authorized browser workflows to real isolated Django on loopback only."""

    def log_message(self, *_args):
        pass

    def proxy(self):
        path = urlsplit(self.path).path
        if path.startswith(PRIVATE):
            with LOCK:
                CALLS[self.command, path] += 1
            if self.command == "GET":
                time.sleep(DELAY)
        body = self.rfile.read(int(self.headers.get("Content-Length", 0))) or None
        headers = {key: val for key, val in self.headers.items()
                   if key.lower() in {"authorization", "accept", "content-type"}}
        conn = HTTPConnection("127.0.0.1", BACKEND, timeout=20)
        try:
            conn.request(self.command, self.path, body=body, headers=headers)
            response = conn.getresponse()
            payload = response.read()
            self.send_response(response.status)
            for key, val in response.getheaders():
                if key.lower() in {"content-type", "content-disposition", "cache-control", "vary"}:
                    self.send_header(key, val)
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)
        except BrokenPipeError:
            pass
        finally:
            conn.close()

    do_GET = do_POST = do_PATCH = proxy


def measure(browser, origin, route, marker):
    with signed_context(browser, origin, 390, 844) as ctx:
        page = ctx.new_page()
        cdp = ctx.new_cdp_session(page)
        cdp.send("Network.enable")
        cdp.send("Network.setCacheDisabled", {"cacheDisabled": True})
        cdp.send("Network.emulateNetworkConditions", {
            "offline": False, "latency": 120,
            "downloadThroughput": 200_000, "uploadThroughput": 95_000,
        })
        cdp.send("Emulation.setCPUThrottlingRate", {"rate": 4})
        with LOCK:
            CALLS.clear()
        response = page.goto(origin + route, wait_until="commit")
        assert response and response.ok, (origin, route, response.status if response else None)
        expect(page.get_by_role("heading", name=marker, exact=True)).to_be_visible(timeout=20_000)
        timing = page.evaluate("({ready: performance.now(), firstByte: performance.getEntriesByType('navigation')[0].responseStart})")
        page.wait_for_load_state("load")
        with LOCK:
            timing["tutor_reads"] = sum(count for (method, _), count in CALLS.items() if method == "GET")
            timing["earnings_reads"] = CALLS["GET", PRIVATE + "earnings/"]
            timing["video_reads"] = CALLS["GET", PRIVATE + "videos/"]
        layout_fits(page)
        return timing


def workflows(browser, owner, run_db):
    from content.models import TutorAvailabilitySlot
    from content.library_models import LibraryResource
    from content.tutor_personnel_models import TutorPersonnelRecord

    with signed_context(browser, CURRENT, 390, 844) as ctx:
        page = ctx.new_page()
        result = page.goto(CURRENT + "/tutor/dashboard")
        assert result and "no-store" in result.headers.get("cache-control", "")
        expect(page.get_by_role("heading", name=f"Welcome, {NAME}.")).to_be_visible()
        contacts = page.locator('dl[aria-label="Your private contact details"]')
        expect(contacts.get_by_text(owner.email, exact=True)).to_be_visible()
        expect(contacts.get_by_text(CELL, exact=True)).to_be_visible()
        page.get_by_role("link", name="Performance", exact=True).click()
        expect(page.get_by_role("heading", name="Student performance")).to_be_visible()
        page.get_by_role("link", name="Earnings", exact=True).click()
        expect(page.get_by_role("heading", name="Confirmed bank payments")).to_be_visible()
        page.get_by_role("link", name="Teaching", exact=True).click()
        expect(page.get_by_role("heading", name="Teaching activity")).to_be_visible()
        slot = page.locator('section[aria-labelledby="new-tutor-slot"]')
        slot.get_by_label("Grade / level").select_option("Grade 12")
        slot.locator('[name="starts_at"]').fill(f"{date.today() + timedelta(days=3)}T14:00")
        slot.locator('[name="duration_hours"]').fill("2")
        slot.locator('[name="zoom_join_url"]').fill("https://zoom.example.test/j/123456789")
        slot.get_by_role("button", name="Publish tutor availability").click()
        expect(page.get_by_text("Your tutor availability has been published.")).to_be_visible()
        assert run_db(lambda: TutorAvailabilitySlot.objects.get(tutor=owner).duration_hours) == 2
        page.get_by_text("Edit session details", exact=True).click()
        page.locator("#slots-list details [name=duration_hours]").fill("3")
        page.get_by_role("button", name="Save changes").click()
        expect(page.get_by_text("Your session has been updated.")).to_be_visible()
        assert run_db(lambda: TutorAvailabilitySlot.objects.get(tutor=owner).duration_hours) == 3
        page.get_by_role("button", name="Pause this unbooked slot").click()
        expect(page.get_by_text("Your availability has been paused.")).to_be_visible()
        assert not run_db(lambda: TutorAvailabilitySlot.objects.get(tutor=owner).is_active)

        page.get_by_role("link", name="Library", exact=False).filter(has=page.get_by_role("heading", name="Library", exact=True)).click()
        expect(page.get_by_role("heading", name="Library", exact=True)).to_be_visible()
        page.get_by_text("Upload a document for students").click()
        page.locator('[name="title"]').fill("Private lesson worksheet fixture")
        page.locator('[name="subject"]').fill("Mathematics")
        page.locator('select[name="curriculum"]').select_option("caps")
        page.locator('select[name="level"]').select_option("Grade 12")
        page.locator('[name="file"]').set_input_files({"name": "worksheet.txt", "mimeType": "text/plain", "buffer": b"Isolated tutor worksheet\n"})
        page.locator('[name="sharing_permitted"]').check()
        page.get_by_role("button", name="Upload to Library").click()
        expect(page.get_by_role("heading", name="Private lesson worksheet fixture")).to_be_visible(timeout=15_000)
        page.get_by_role("button", name="Hide from students").click()
        expect(page.get_by_role("button", name="Publish for students")).to_be_visible()
        assert not run_db(lambda: LibraryResource.objects.get(title="Private lesson worksheet fixture").is_published)

        page.goto(CURRENT + "/tutor/dashboard/personnel")
        expect(page.get_by_text(CONTRACT)).to_be_visible()
        form = page.locator("form").filter(has=page.get_by_role("heading", name="Leave request"))
        starts = date.today() + timedelta(days=4)
        form.locator('[name="start_date"]').fill(str(starts))
        form.locator('[name="end_date"]').fill(str(starts + timedelta(days=1)))
        form.locator('[name="body"]').fill("Synthetic leave request for isolated test")
        form.locator('[name="signed_name"]').fill(NAME)
        form.locator('[name="consent"]').check()
        form.get_by_role("button", name="Submit confirmed form").click()
        expect(page.get_by_text("Form saved.", exact=False)).to_be_visible(timeout=20_000)
        assert run_db(lambda: TutorPersonnelRecord.objects.filter(tutor=owner, kind="leave", status="submitted").count()) == 1
        page.goto(CURRENT + "/tutor/dashboard")
        page.get_by_role("link", name="Lesson videos", exact=False).click()
        expect(page.get_by_role("listitem").filter(has_text=VIDEO)).to_contain_text("Awaiting review")
    with signed_context(browser, CURRENT, 320, 720, who="other") as ctx:
        page = ctx.new_page()
        page.goto(CURRENT + "/tutor/dashboard")
        expect(page.get_by_role("heading", name="Tutor access requires approval")).to_be_visible()
        assert CELL not in page.content() and owner.email not in page.content()
        page.goto(CURRENT + "/tutor/dashboard/videos")
        expect(page.get_by_role("alert").filter(has_text="Tutor access requires academy approval")).to_be_visible()
        assert VIDEO not in page.content()
        page.goto(CURRENT + "/tutor/dashboard/personnel")
        expect(page.get_by_role("alert").filter(has_text="tutor approval required")).to_be_visible()
        assert CONTRACT not in page.content()
    with signed_context(browser, CURRENT, 320, 720, signed=False) as ctx:
        page = ctx.new_page()
        for route in ("", "/videos", "/library", "/personnel"):
            page.goto(CURRENT + "/tutor/dashboard" + route)
            page.wait_for_url("**/tutor/login")
            assert CELL not in page.content() and owner.email not in page.content()
    print("PASS: timetable publish/edit/pause, tabs and earnings, Library upload/hide, personnel leave and video ownership, including revoked/anonymous denial.")


def main():
    db = urlsplit(os.environ["DATABASE_URL"])
    assert (db.scheme == "sqlite" and db.path.endswith("/amaris-tutor-speed-e2e.sqlite3")) or (
        db.scheme == "postgres" and db.hostname == "127.0.0.1" and db.path == "/amaris_tutor_speed_e2e"
    ), "Refuse to use a shared database"
    assert all(urlsplit(origin).hostname == "127.0.0.1" for origin in (CURRENT, BASELINE, AUTH_ORIGIN))
    root = Path(os.environ.get("TUTOR_BACKEND_ROOT", Path(__file__).resolve().parents[2] / "backend"))
    sys.path.insert(0, str(root))
    os.environ["DJANGO_SETTINGS_MODULE"] = "amaris_cms.settings"
    import django
    django.setup()
    from django.contrib.auth import get_user_model
    from django.contrib.auth.models import Group
    from content.models import TutorApplication, TutorTeachingScope, VideoAsset
    from content.tutor_personnel_models import TutorPersonnelRecord
    owner = get_user_model().objects.create_user(username="tutor-performance-fixture", email="owner@example.test",
                                                 first_name="Tutor Performance", last_name="Fixture")
    owner.groups.add(Group.objects.create(name="Tutors"))
    TutorTeachingScope.objects.create(tutor=owner, curriculum="caps", level="Grade 12")
    TutorApplication.objects.create(supabase_user_id=SESSIONS["owner"]["user"]["id"],
                                    email=owner.email, full_name=NAME, phone=CELL)
    VideoAsset.objects.create(title=VIDEO, provider="s3", aws_media_key="private/test-fixture.mp4", submitted_by=owner)
    TutorPersonnelRecord.objects.create(tutor=owner, kind="contract", body=CONTRACT)
    servers = [ThreadingHTTPServer(("127.0.0.1", AUTH_PORT), FixtureServer),
               ThreadingHTTPServer(("127.0.0.1", 8000), LocalProxy)]
    for server in servers:
        Thread(target=server.serve_forever, daemon=True).start()
    try:
        probe = Request(f"http://127.0.0.1:{BACKEND}" + PRIVATE + "dashboard/", headers={
            "Authorization": "Bearer " + SESSIONS["owner"]["access_token"], "Accept": "application/json",
        })
        with urlopen(probe, timeout=15) as response:
            assert json.load(response)["tutor"]["name"] == NAME
        with sync_playwright() as pw, ThreadPoolExecutor(max_workers=1) as pool:
            browser = pw.chromium.launch(executable_path=os.environ.get("CHROME") or None, args=["--no-sandbox"])
            measurements = {}
            for path, marker in (() if os.environ.get("TUTOR_WORKFLOWS_ONLY") == "true" else (("", "Teaching activity"), ("/library", "Library"),
                                 ("/personnel", "Employment and personnel forms"))):
                route = "/tutor/dashboard" + path
                measurements[route] = {}
                for label, origin in (("baseline", BASELINE), ("candidate", CURRENT)):
                    samples = [measure(browser, origin, route, marker) for _ in range(3)]
                    measurements[route][label] = {key: median(item[key] for item in samples) for key in samples[0]}
            print(json.dumps(measurements, indent=2), flush=True)
            main_stats = measurements.get("/tutor/dashboard", {}).get("candidate")
            if main_stats is not None:
                assert main_stats["earnings_reads"] == main_stats["video_reads"] == 0
            workflows(browser, owner, lambda f: pool.submit(f).result())
    finally:
        for server in servers:
            server.shutdown()


if __name__ == "__main__":
    main()
