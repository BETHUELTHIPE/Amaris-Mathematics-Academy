"""Tutor Library browser and Django acceptance with local storage and a loopback Auth fixture."""

import os
import subprocess
import sys
import tempfile
from pathlib import Path
from urllib.request import urlopen

import student_dashboard_speed as fixture
from playwright.sync_api import expect, sync_playwright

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
        env["FIXTURE_TUTOR_EMAIL"] = fixture.SESSIONS["owner"]["user"]["email"]
        env["FIXTURE_OTHER_EMAIL"] = fixture.SESSIONS["other"]["user"]["email"]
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
from content.models import TutorTeachingScope
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
import os
group = Group.objects.create(name="Tutors")
for name, email in (("owner", os.environ["FIXTURE_TUTOR_EMAIL"]), ("other", os.environ["FIXTURE_OTHER_EMAIL"])):
    tutor = get_user_model().objects.create_user(name, email=email)
    tutor.groups.add(group)
    if name == "owner":
        for curriculum, level in (("caps", "Grade 10"), ("ncv", "NCV Level 3")):
            TutorTeachingScope.objects.create(tutor=tutor, curriculum=curriculum, level=level)

for key, level, uid, title in [
    ("caps", "Grade 10", "00000000-0000-4000-8000-000000000011", "CAPS Grade 10 Algebra"),
    ("ieb", "Grade 10", "00000000-0000-4000-8000-000000000012", "IEB Grade 10 Algebra"),
    ("ncv", "NCV Level 3", "00000000-0000-4000-8000-000000000013", "NCV Level 3 Algebra"),
    ("caps", "Grade 12", "00000000-0000-4000-8000-000000000014", "CAPS Grade 12 Algebra"),
]:
    LibraryResource.objects.create(id=uid, title=title, subject="Mathematics", curriculum=key, level=level,
        resource_type="worksheet", sharing_permitted=True, is_published=True,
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

                try:
                    context = fixture.signed_context(browser, ORIGIN, 390, 844, who="owner")
                    try:
                        page = context.new_page()
                        page.goto(ORIGIN + "/tutor/dashboard/library")
                        expect(page.get_by_role("heading", name="Your approved teaching grades and levels")).to_be_visible()
                        expect(page.get_by_role("heading", name="CAPS Grade 10 Algebra", exact=True)).to_be_visible()
                        expect(page.get_by_role("heading", name="NCV Level 3 Algebra", exact=True)).to_be_visible()
                        expect(page.get_by_role("heading", name="IEB Grade 10 Algebra", exact=True)).to_have_count(0)
                        expect(page.get_by_role("heading", name="CAPS Grade 12 Algebra", exact=True)).to_have_count(0)
                        page.get_by_text("Upload a document for students").click()
                        page.locator('select[name="curriculum"]').select_option("caps")
                        expect(page.locator('select[name="level"] option')).to_have_count(2)
                        expect(page.locator('select[name="level"] option', has_text="Grade 10")).to_have_count(1)
                        base = ORIGIN + "/api/library/00000000-0000-4000-8000-0000000000"
                        allowed = context.request.get(base + "11/download?role=tutor")
                        assert allowed.ok and b"Synthetic" in allowed.body()
                        for suffix in ("12", "14"):
                            denied = context.request.get(base + suffix + "/download?role=tutor")
                            assert denied.status == 404
                    finally:
                        context.close()
                    context = fixture.signed_context(browser, ORIGIN, 1440, 844, who="other")
                    try:
                        page = context.new_page()
                        page.goto(ORIGIN + "/tutor/dashboard/library")
                        expect(page.get_by_text("No teaching grades or levels are assigned yet.", exact=False)).to_be_visible()
                        expect(page.get_by_role("heading", name="CAPS Grade 10 Algebra", exact=True)).to_have_count(0)
                    finally:
                        context.close()
                finally:
                    browser.close()
                print("TUTOR_GRADE_BROWSER_OK multi_scope exact_download cross_curriculum_denied no_assignment")
        finally:
            for process in reversed(processes):
                process.terminate()
            for process in reversed(processes):
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()
            auth.shutdown()


if __name__ == "__main__":
    main()
