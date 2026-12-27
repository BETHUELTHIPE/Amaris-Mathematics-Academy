"""Browser and Django acceptance with local storage and a loopback Auth fixture."""

import os
import subprocess
import sys
import tempfile
from pathlib import Path
from urllib.request import urlopen

from playwright.sync_api import expect, sync_playwright

import student_dashboard_speed as fixture

ROOT = Path(__file__).resolve().parents[2]
AUTH = fixture.AUTH_ORIGIN
ORIGIN = "http://127.0.0.1:3011"
API = "http://127.0.0.1:8912"
KEY = "local-curriculum-acceptance-only"


def launch(command, directory, env):
    return subprocess.Popen(command, cwd=directory, env=env)


def wait_http(url):
    for _ in range(120):
        try:
            urlopen(url, timeout=1).close()
            return
        except OSError:
            fixture.time.sleep(.25)
    raise RuntimeError(f"Local acceptance service did not respond: {url}")


def main():
    from http.server import ThreadingHTTPServer
    from threading import Thread

    # These were issued for localhost, not by a live auth service.
    fixture.SESSIONS["owner"]["user"]["user_metadata"].update(curriculum="caps", academic_level="Grade 10")
    fixture.SESSIONS["other"]["user"]["user_metadata"].update(curriculum="ieb", academic_level="Grade 10")
    _, legacy = list(fixture.student_sessions())[-1]
    legacy["user"]["email_confirmed_at"] = "2026-12-01T00:00:00Z"
    # A Google account brings a name and nothing else.
    legacy["user"]["user_metadata"] = {"full_name": "Morgan Fixture"}
    fixture.SESSIONS["google"] = legacy
    del fixture.SESSIONS["unverified"]
    auth = ThreadingHTTPServer(("127.0.0.1", fixture.AUTH_PORT), fixture.FixtureServer)
    Thread(target=auth.serve_forever, daemon=True).start()
    with tempfile.TemporaryDirectory() as temp:
        # Do not inherit any real AWS, database, mail, or provider credentials.
        env = {k: os.environ[k] for k in ("PATH", "HOME", "LANG", "SYSTEMROOT") if k in os.environ}
        env.update(DJANGO_DEBUG="1", DATABASE_URL=f"sqlite:///{temp}/db.sqlite3",
                   DJANGO_SETTINGS_MODULE="curriculum_test_settings", PYTHONPATH=temp, SUPABASE_URL=AUTH,
                   SUPABASE_PUBLISHABLE_KEY=KEY, SITE_URL=ORIGIN, CMS_API_URL=API + "/api/v1",
                   HOST="127.0.0.1", PORT="3011",
                   WRANGLER_LOG_PATH=f"{temp}/wrangler.log")
        Path(temp, "curriculum_test_settings.py").write_text(
            "from amaris_cms.settings import *\n"
            "CACHES = {alias: {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache', "
            "'LOCATION': alias} for alias in CACHES}\n"
            f"MEDIA_ROOT = {str(Path(temp, 'media'))!r}\n"
        )
        backend = ROOT / "backend"
        subprocess.run([sys.executable, "manage.py", "migrate", "--noinput"], env=env, cwd=backend,
                       check=True, stdout=subprocess.DEVNULL)
        seed = r"""
from django.core.files.uploadedfile import SimpleUploadedFile
from content.library_models import LibraryResource
for key, level, uid, title in [
    ("caps", "Grade 10", "00000000-0000-4000-8000-000000000011", "CAPS Grade 10 Algebra"),
    ("ieb", "Grade 10", "00000000-0000-4000-8000-000000000012", "IEB Grade 10 Algebra"),
    ("ncv", "NCV Level 3", "00000000-0000-4000-8000-000000000013", "NCV Level 3 Algebra"),
    ("caps", "Grade 12", "00000000-0000-4000-8000-000000000014", "CAPS Grade 12 Algebra"),
]:
    LibraryResource.objects.create(id=uid, title=title, subject="Mathematics", curriculum=key, level=level,
        resource_type="worksheet", sharing_permitted=True,
        file=SimpleUploadedFile("algebra.pdf", b"%PDF-1.4\nSynthetic\n%%EOF"))
"""
        subprocess.run([sys.executable, "manage.py", "shell", "-c", seed], env=env, cwd=backend,
                       check=True, stdout=subprocess.DEVNULL)
        processes = [
            launch([sys.executable, "manage.py", "runserver", "127.0.0.1:8912", "--noreload"], backend, env),
            launch(["node", ".output/server/index.mjs"], ROOT / "frontend", env),
        ]
        try:
            wait_http(f"{API}/health/live/")
            wait_http(ORIGIN + "/register")
            chromium = os.getenv("CHROMIUM_EXECUTABLE")
            with sync_playwright() as driver:
                browser = driver.chromium.launch(executable_path=chromium, args=["--no-sandbox"])
                context = fixture.signed_context(browser, ORIGIN, 390, 844, signed=False)
                page = context.new_page()
                page.goto(ORIGIN + "/register")
                curriculum = page.locator('select[name="curriculum"]')
                curriculum.select_option("caps")
                expect(page.locator('select[name="academicLevel"]').locator("option")).to_have_count(6)  # Grades 8 to 12
                page.locator('select[name="academicLevel"]').select_option("Grade 10")
                curriculum.select_option("ieb")
                expect(page.locator('select[name="academicLevel"]')).to_have_value("")
                curriculum.select_option("ncv")
                expect(page.locator('select[name="academicLevel"]').locator("option")).to_have_count(4)
                expect(page.locator('select[name="academicLevel"]').locator("option", has_text="NCV Level 3")).to_have_count(1)
                # Pick a school from the official list, by name and then by keyboard.
                school = page.locator('[name="institution"]')
                school.press_sequentially("baleni high")
                expect(page.locator("[role=option]")).to_have_count(3)
                expect(page.locator("[role=option]").first).to_contain_text("Bizana, Eastern Cape")
                if picture := os.getenv("SCHOOL_PICTURE"):
                    school.evaluate("field => field.scrollIntoView({ block: 'center', behavior: 'instant' })")
                    page.screenshot(path=picture)
                fixture.layout_fits(page)
                school.press("ArrowDown")
                school.press("ArrowDown")
                school.press("Enter")
                expect(school).to_have_value("Baleni Secondary School")
                expect(page.locator('[name="schoolCode"]')).to_have_value("200500013")
                school.press_sequentially(" x")
                expect(page.locator('[name="schoolCode"]')).to_have_value("")
                context.close()

                for who, title, allowed_end, denied_end in (
                    ("owner", "CAPS Grade 10 Algebra", "11", "12"),
                    ("other", "IEB Grade 10 Algebra", "12", "11"),
                    ("google", "NCV Level 3 Algebra", "13", "14"),
                ):
                    ctx = fixture.signed_context(browser, ORIGIN, 390 if who != "other" else 1440, 844, who=who)
                    page = ctx.new_page()
                    if who == "google":
                        page.goto(ORIGIN + "/dashboard/library")
                        page.wait_for_url("**/account/complete-profile?next=**")
                        page.wait_for_load_state("networkidle")
                        for name in ("mobile", "province", "city", "curriculum", "institution", "terms"):
                            expect(page.locator(f'[name="{name}"][required]')).to_have_count(1)
                        fixture.layout_fits(page)
                        if picture := os.getenv("REGISTRATION_PICTURE"):
                            page.screenshot(path=picture, full_page=True)
                        page.locator('[name="mobile"]').fill("-------")
                        page.get_by_role("button", name="Save and continue").click()
                        assert not page.locator('[name="mobile"]').evaluate("field => field.checkValidity()")
                        page.locator('[name="mobile"]').fill("071 234 5678")
                        page.locator('[name="province"]').select_option("Gauteng")
                        page.locator('[name="city"]').select_option("Pretoria")
                        page.locator('[name="institution"]').press_sequentially("false bay")
                        page.get_by_role("option", name="False Bay TVET College").click()
                        page.get_by_label("Under 18").check()
                        page.locator('[name="parentName"]').fill("Fixture Parent")
                        page.locator('[name="parentEmail"]').fill("parent@example.test")
                        page.locator('[name="terms"]').check()
                        page.locator('select[name="curriculum"]').select_option("ncv")
                        page.locator('select[name="academicLevel"]').select_option("NCV Level 3")
                        page.get_by_role("button", name="Save and continue").click()
                        page.wait_for_url("**/dashboard/library")
                        # Saving renews the sign-in cookie as Secure, which ctx.request will not send over http.
                        ctx.add_cookies([{**cookie, "secure": False} for cookie in ctx.cookies()])
                    page.goto(ORIGIN + "/dashboard/library")
                    expect(page.get_by_role("heading", name=title, exact=True)).to_be_visible()
                    for other_title in ("CAPS Grade 10 Algebra", "IEB Grade 10 Algebra", "NCV Level 3 Algebra",
                                        "CAPS Grade 12 Algebra"):
                        if other_title != title:
                            expect(page.get_by_role("heading", name=other_title, exact=True)).to_have_count(0)
                    file_prefix = f"{ORIGIN}/api/library/00000000-0000-4000-8000-0000000000"
                    allowed = ctx.request.get(f"{file_prefix}{allowed_end}/download")
                    assert allowed.status == 200 and allowed.body().startswith(b"%PDF-1.4")
                    assert ctx.request.get(f"{file_prefix}{denied_end}/download?view=inline").status == 404
                    textbook_route = f"{ORIGIN}/dashboard/library/textbooks"
                    catalog = ctx.request.get(textbook_route)
                    assert catalog.status == 200
                    books = catalog.json()["books"]
                    expected = {"owner": "caps", "other": "ieb"}.get(who)
                    if expected:
                        assert books and {(book["curriculum"], book["level"]) for book in books} == {(expected, 10)}
                    else:
                        assert not books
                    other_curriculum = "ieb" if who == "owner" else "caps"
                    denied_book = f"{other_curriculum}-caps-mathematics-7a-en-learner-pdf"
                    denied = ctx.request.get(f"{textbook_route}/{denied_book}?mode=read", max_redirects=0)
                    assert denied.status == 404 and not denied.headers.get("location")
                    fixture.layout_fits(page)
                    if who == "google":
                        page.goto(ORIGIN + "/dashboard/learning-profile")
                        expect(page.get_by_text("False Bay TVET College, Western Cape")).to_be_visible()
                        page.locator('[name="institution"]').fill("New Village School")
                        page.get_by_role("button", name="Save school").click()
                        expect(page.get_by_text("Your school is saved.")).to_be_visible()
                        expect(page.get_by_text("New Village School", exact=True)).to_be_visible()
                    if who == "owner":
                        # A new school year has started since this learner last gave their grade.
                        question = page.get_by_role("heading", name="Which grade are you in this year")
                        page.goto(ORIGIN + "/dashboard")
                        expect(question).to_have_count(0)
                        subprocess.run([sys.executable, "manage.py", "shell", "-c",
                                        "from content.models import StudentRecord as S; "
                                        "S.objects.filter(academic_level='Grade 10', curriculum='caps').update(grade_year=2020)"],
                                       env=env, cwd=backend, check=True, stdout=subprocess.DEVNULL)
                        page.reload()
                        expect(question).to_be_visible()
                        fixture.layout_fits(page)
                        if picture := os.getenv("NEW_YEAR_PICTURE"):
                            question.scroll_into_view_if_needed()
                            page.screenshot(path=picture)
                        page.get_by_role("button", name="I moved up to Grade 11").click()
                        expect(page.get_by_text("CAPS · Grade 11")).to_be_visible()
                        expect(question).to_have_count(0)
                    print(f"CURRICULUM_ACCESS_PASSED {who}", flush=True)
                    ctx.close()
                browser.close()
        finally:
            for proc in processes:
                proc.terminate()
            for proc in processes:
                proc.wait(timeout=15)
    auth.shutdown()


if __name__ == "__main__":
    main()
