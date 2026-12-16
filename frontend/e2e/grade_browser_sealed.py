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
    fixture.SESSIONS["legacy"] = legacy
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
        container_base = ["docker", "run", "--rm", "--network", "host"]
        fixture_user = ["--user", f"{os.getuid()}:{os.getgid()}"]
        dj = {
            "DJANGO_DEBUG": "true",
            "DJANGO_SECRET_KEY": "synthetic-local-container-only",
            "DATABASE_URL": "sqlite:////qa/db.sqlite3",
            "SUPABASE_DATABASE_REQUIRED": "false",
            "DJANGO_SETTINGS_MODULE": "curriculum_test_settings",
            "PYTHONPATH": "/qa",
            "SUPABASE_URL": AUTH,
            "SUPABASE_PUBLISHABLE_KEY": KEY,
            "SITE_URL": ORIGIN,
            "DJANGO_SECURE_SSL_REDIRECT": "false",
        }
        settings = Path(temp, "curriculum_test_settings.py")
        settings.write_text(settings.read_text().replace(str(Path(temp, "media")), "/qa/media"))
        def django(*command):
            args = [arg for k, v in dj.items() for arg in ("-e", f"{k}={v}")]
            name = ["--name", "amaris-grade-qa-web"] if command[0] == "runserver" else []
            return [*container_base, *name, *fixture_user, *args, "--volume", f"{temp}:/qa", "--entrypoint", "python",
                    "amaris-grade:backend", "manage.py", *command]
        subprocess.run(django("migrate", "--noinput"), env=env, cwd=backend, check=True)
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
        subprocess.run(django("shell", "-c", seed), env=env, cwd=backend, check=True)
        processes = [
            launch(django("runserver", "127.0.0.1:8912", "--noreload"), backend, env),
            launch([*container_base, "--name", "amaris-grade-qa-frontend", "-e", f"SUPABASE_URL={AUTH}", "-e", f"SUPABASE_PUBLISHABLE_KEY={KEY}",
                    "-e", f"SITE_URL={ORIGIN}", "-e", f"CMS_API_URL={API}/api/v1", "-e", "HOST=127.0.0.1",
                    "-e", "PORT=3011", "amaris-grade:frontend"], ROOT / "frontend", env),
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
                expect(page.locator('select[name="academicLevel"]').locator("option")).to_have_count(7)
                page.locator('select[name="academicLevel"]').select_option("Grade 10")
                curriculum.select_option("ieb")
                expect(page.locator('select[name="academicLevel"]')).to_have_value("")
                curriculum.select_option("ncv")
                expect(page.locator('select[name="academicLevel"]').locator("option")).to_have_count(4)
                expect(page.locator('select[name="academicLevel"]').locator("option", has_text="NCV Level 3")).to_have_count(1)
                context.close()

                for who, title, allowed_end, denied_end in (
                    ("owner", "CAPS Grade 10 Algebra", "11", "12"),
                    ("other", "IEB Grade 10 Algebra", "12", "11"),
                    ("legacy", "NCV Level 3 Algebra", "13", "14"),
                ):
                    ctx = fixture.signed_context(browser, ORIGIN, 390 if who != "other" else 1440, 844, who=who)
                    page = ctx.new_page()
                    if who == "legacy":
                        page.goto(ORIGIN + "/dashboard/learning-profile")
                        page.locator('select[name="curriculum"]').select_option("ncv")
                        page.locator('select[name="academicLevel"]').select_option("NCV Level 3")
                        page.get_by_role("button", name="Save learning profile").click()
                        page.wait_for_url("**/dashboard")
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
                    print(f"CURRICULUM_ACCESS_PASSED {who}", flush=True)
                    ctx.close()
                browser.close()
        finally:
            # Stop the actual containers, not just their foreground docker clients.
            subprocess.run(
                ["docker", "rm", "-f", "amaris-grade-qa-web", "amaris-grade-qa-frontend"],
                check=False, timeout=15, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            )
            for proc in processes:
                try:
                    proc.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait(timeout=5)
    auth.shutdown()


if __name__ == "__main__":
    main()
