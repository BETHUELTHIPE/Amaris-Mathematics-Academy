"""Browser contact/privacy acceptance against real Django and disposable test records.

The Supabase Auth response is a loopback-only synthetic fixture; no school data,
credentials, messages, external provider calls, or shared AWS services are used.
"""
import os
import sys
from concurrent.futures import ThreadPoolExecutor
from http.server import ThreadingHTTPServer
from pathlib import Path
from threading import Thread
from urllib.parse import urlsplit

from playwright.sync_api import expect, sync_playwright

from student_dashboard_speed import AUTH_ORIGIN, AUTH_PORT, CURRENT, SESSIONS, FixtureServer, layout_fits, signed_context


def main():
    db = urlsplit(os.environ["DATABASE_URL"])
    assert (db.scheme == "sqlite" and db.path.endswith("/amaris-tutor-contact-e2e.sqlite3")) or (
        db.scheme == "postgres" and db.hostname == "127.0.0.1" and db.path == "/amaris_tutor_contact_e2e"
    ), "Refuse to use a shared database"
    assert urlsplit(CURRENT).hostname == "127.0.0.1" and os.environ["SUPABASE_URL"] == AUTH_ORIGIN
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "backend"))
    os.environ["DJANGO_SETTINGS_MODULE"] = "amaris_cms.settings"
    import django
    django.setup()
    from django.contrib.auth import get_user_model
    from django.contrib.auth.models import Group
    from content.tutor_application_models import TutorApplication

    approval = Group.objects.create(name="Tutors")
    user_model = get_user_model()
    owner = user_model.objects.create_user(username="contact-tutor-one", email="owner@example.test")
    other = user_model.objects.create_user(username="contact-tutor-two", email="other@example.test",
                                           first_name="Second Tutor", last_name="Fixture")
    owner.groups.add(approval)
    other.groups.add(approval)
    contact = ("Tutor Riley de la Cruz", owner.email, "+27 71 000 0001")
    TutorApplication.objects.create(supabase_user_id=SESSIONS["owner"]["user"]["id"], email=owner.email,
                                    full_name=contact[0], phone=contact[2], review_notes="Never show recruitment notes")
    fixture = ThreadingHTTPServer(("127.0.0.1", AUTH_PORT), FixtureServer)
    Thread(target=fixture.serve_forever, daemon=True).start()
    try:
        with sync_playwright() as pw:
            browser = pw.chromium.launch(executable_path=os.getenv("CHROME") or None, args=["--no-sandbox"])
            dashboard = CURRENT + "/tutor/dashboard"
            for width, height in ((320, 720), (1440, 1000)):
                with signed_context(browser, CURRENT, width, height) as ctx:
                    page = ctx.new_page()
                    response = page.goto(dashboard, wait_until="domcontentloaded")
                    assert response and response.ok
                    cache = response.headers.get("cache-control", "")
                    assert "no-store" in cache and "private" in cache
                    region = page.get_by_role("region", name="Your details")
                    for value in ("Full name", "Email address", "Cell phone number", *contact):
                        expect(region.get_by_text(value, exact=True)).to_be_visible()
                    assert "Never show recruitment notes" not in page.content()
                    layout_fits(page)
            with signed_context(browser, CURRENT, 320, 720, who="other") as ctx:
                page = ctx.new_page()
                page.goto(dashboard)
                region = page.get_by_role("region", name="Your details")
                for value in ("Second Tutor Fixture", other.email, "Not on file"):
                    expect(region.get_by_text(value, exact=True)).to_be_visible()
                assert not any(value in page.content() for value in contact)
                with ThreadPoolExecutor(max_workers=1) as pool:
                    pool.submit(other.groups.remove, approval).result()
                page.reload()
                expect(page.get_by_role("heading", name="Tutor access requires approval")).to_be_visible()
                expect(page.get_by_role("region", name="Your details")).to_have_count(0)
                assert not any(value in page.content() for value in contact)
            for who, expected in (("unverified", "**/tutor/verify-email?email=**"), ("anonymous", "**/tutor/login")):
                with signed_context(browser, CURRENT, 320, 720, who=who, signed=who != "anonymous") as ctx:
                    page = ctx.new_page()
                    page.goto(dashboard)
                    page.wait_for_url(expected)
                    expect(page.get_by_role("region", name="Your details")).to_have_count(0)
                    assert not any(value in page.content() for value in contact)
            print("PASS: 320/1440px tutor contact card, no-store, missing number, second tutor isolation, revoked approval, sign-out and unverified gates.")
    finally:
        fixture.shutdown()


if __name__ == "__main__":
    main()
