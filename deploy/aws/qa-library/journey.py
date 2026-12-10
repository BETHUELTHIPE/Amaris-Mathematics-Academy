"""Mobile browser Library publication on exact staged web image pair; isolated ledger."""
import json
import os
import re
import subprocess
import sys
import traceback
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

from playwright.sync_api import expect, sync_playwright

ORIGIN = "https://16.171.164.5"
FRONT = "http://127.0.0.1:3101"
BASELINE = "http://127.0.0.1:3102"
BACK = "http://127.0.0.1:8100"
FIXTURE = b"Amaris synthetic Library worksheet\nDifferentiate x^2.\n"
TITLE = "QA FULFILLED ALGEBRA WORKSHEET"


def django(mode, resource=""):
    cmd = [
        "docker", "exec", "-e", "QA_STAFF_PASSWORD", "-e", "TUTOR_QA_EMAIL", "-e", "OWNER_QA_EMAIL",
        "-e", "OWNER_QA_ID", "-e", f"QA_LIBRARY_MODE={mode}", "-e", f"QA_RESOURCE={resource}",
        "student-e2e-api", "python", "manage.py", "shell", "-c",
        'exec(open("/tmp/qa-library-ledger.py").read())',
    ]
    result = subprocess.run(cmd, capture_output=True, timeout=30, check=False)
    if result.returncode:
        # Do not dump fixture session cookies, mail aliases, or logs.
        raise AssertionError("isolated Library ledger check failed")
    output = result.stdout.decode()
    result = next((line.removeprefix("QA_JSON ") for line in output.splitlines() if line.startswith("QA_JSON ")), "")
    return json.loads(result)


def test():
    staff = django("actors")
    for actor, kind in (("OWNER", "student"), ("TUTOR", "tutor")):
        key = os.environ["QA_PUBLIC_KEY"]
        auth = Request("https://atyhhjwwxgzeurnwayay.supabase.co/auth/v1/token?grant_type=password",
                       headers={"apikey": key, "Content-Type": "application/json"},
                       data=json.dumps({"email": os.environ[f"{actor}_QA_EMAIL"], "password": os.environ[f"{actor}_QA_PASSWORD"]}).encode())
        with urlopen(auth, timeout=20) as reply:
            token = json.load(reply)["access_token"]
        try:
            with urlopen(Request(BACK + f"/api/v1/{kind}/library/", headers={"Authorization": "Bearer " + token}), timeout=20) as response:
                print(f"Isolated Django Library role {kind}: HTTP {response.status}.", flush=True)
                assert response.status == 200
        except HTTPError as error:
            print(f"Isolated Django Library role {kind}: HTTP {error.code}.", flush=True)
            raise AssertionError("exact backend Library role probe failed") from None

    def forward(route, frontend):
        url = urlsplit(route.request.url)
        assert url.scheme == "https" and url.netloc == urlsplit(ORIGIN).netloc
        host = BACK if url.path.startswith("/admin/") or url.path.startswith("/static/") else frontend
        headers = {
            **route.request.all_headers(),
            "host": url.netloc,
            "x-forwarded-host": url.netloc,
            "x-forwarded-proto": "https",
            "x-forwarded-port": "443",
        }
        opts = {"url": host + url.path + ("?" + url.query if url.query else ""), "headers": headers,
                "max_redirects": 0, "timeout": 25_000}
        if route.request.method in {"POST", "PATCH"} and route.request.post_data_buffer is not None:
            headers.pop("content-length", None)
            opts["post_data"] = route.request.post_data_buffer
        response = route.fetch(**opts)
        if route.request.method in {"POST", "PATCH"} and "library" in url.path:
            print(f"Library {route.request.method}: HTTP {response.status}.", flush=True)
        route.fulfill(response=response)

    def new_page(browser, frontend=FRONT):
        context = browser.new_context(viewport={"width": 390, "height": 844}, service_workers="block", accept_downloads=True)
        context.route("**/*", lambda route: route.abort())
        context.route(ORIGIN + "/**", lambda route: forward(route, frontend))
        context.set_default_timeout(28_000)
        return context.new_page()

    def signin(browser, role, tutor=False, frontend=FRONT):
        page = new_page(browser, frontend)
        page.goto(ORIGIN + ("/tutor/login" if tutor else "/login?next=%2Fdashboard"), wait_until="domcontentloaded")
        form = page.locator('form:has(input[name="password"])')
        form.locator('input[name="email"]').fill(os.environ[f"{role}_QA_EMAIL"])
        form.locator('input[name="password"]').fill(os.environ[f"{role}_QA_PASSWORD"])
        form.get_by_role("button", name="Sign in to tutor dashboard" if tutor else "Log in securely").click()
        page.wait_for_url(ORIGIN + ("/tutor/dashboard" if tutor else "/dashboard"))
        return page

    def library(page, title_visible):
        page.goto(ORIGIN + "/dashboard/library", wait_until="domcontentloaded")
        page.get_by_role("searchbox", name="Search Library").fill("FULFILLED ALGEBRA")
        page.get_by_role("button", name="Search", exact=True).click()
        page.wait_for_url(re.compile(r"/dashboard/library\?"))
        row = page.get_by_role("heading", name=TITLE, exact=True)
        if title_visible:
            expect(row).to_be_visible()
        else:
            expect(row).to_have_count(0)

    def download(page):
        with page.expect_download() as pending:
            page.get_by_role("link", name=re.compile(r"Download.*"+TITLE)).click()
        assert pending.value.path().read_bytes() == FIXTURE
        assert pending.value.suggested_filename == "qa-library-calculus.txt"

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(
            env={k: os.environ[k] for k in ("PATH","HOME","LANG","LC_ALL","TZ","TMPDIR") if k in os.environ}
        )
        baseline = signin(browser, "TUTOR", tutor=True, frontend=BASELINE)
        baseline.goto(ORIGIN+"/tutor/dashboard/library", wait_until="domcontentloaded")
        rejection = baseline.evaluate("""async () => {
            const response=await fetch('/api/library/upload',{method:'POST',body:new FormData()});
            return [response.status, (await response.json()).detail];
        }""")
        assert rejection == [403, "Submit documents from the Amaris website."], "baseline 403 cause was not the proxy origin guard"
        print("REPRODUCED: exact deployed frontend returned its cross-origin rejection for the real approved tutor public HTTPS origin.", flush=True)
        baseline.context.close()
        for tail, method in (("/upload","POST"),("/ae487578-a932-4940-8778-fdb2a633631e","PATCH")):
            try:
                request=Request(FRONT+"/api/library"+tail,method=method,data=b"{}",
                                headers={"Origin":"https://example.test","Content-Type":"application/json"})
                urlopen(request,timeout=10)
            except HTTPError as blocked:
                assert blocked.code==403
            else:
                raise AssertionError("foreign origin accepted a Library mutation")
        print("PASS: patched upload and publication both deny a different public origin.",flush=True)
        student = signin(browser, "OWNER")
        tutor = signin(browser, "TUTOR", tutor=True)
        library(student, False)

        response = tutor.goto(ORIGIN+"/tutor/dashboard/library", wait_until="domcontentloaded")
        surface = urlsplit(tutor.url).path
        raw = (tutor.get_by_role("alert").first.text_content(timeout=1000) if tutor.get_by_role("alert").count() else "") or ""
        classification = ("approved-role" if "approved" in raw else "session" if "session" in raw or "Sign in" in raw
                          else "unavailable" if "unavailable" in raw or "confirm" in raw else "none" if not raw else "other")
        form_count = tutor.locator("form:has(input[type=file])").count()
        print(f"Tutor Library HTTP {response.status}; exact route={surface=='/tutor/dashboard/library'}; error={classification}; upload form count={form_count}.", flush=True)
        tutor.get_by_text("Upload a document for students", exact=True).click()
        form = tutor.locator('form:has(input[type="file"])')
        form.locator('[name="title"]').fill(TITLE)
        form.locator('[name="resource_type"]').select_option("worksheet")
        form.locator('[name="subject"]').fill("Mathematics")
        form.locator('[name="level"]').fill("Grade 12")
        form.locator('[name="description"]').fill("Private synthetic worksheet.")
        form.locator('[name="file"]').set_input_files({
            "name":"qa-library-calculus.txt", "mimeType":"text/plain", "buffer":FIXTURE,
        })
        form.locator('[name="sharing_permitted"]').check()
        with tutor.expect_response(lambda r: urlsplit(r.url).path == "/api/library/upload" and r.request.method=="POST") as q:
            form.get_by_role("button", name="Upload to Library").click()
        assert q.value.status == 201
        resource = django("published")["id"]
        assert re.fullmatch("[a-f0-9-]{36}",resource)
        latest = f"/api/library/{resource}/download?role=student"
        library(student, True)
        download(student)
        print("PASS: tutor's real browser upload appeared in student Library search and returned the exact worksheet bytes.", flush=True)

        # Browser-bound fetch is intercepted, unlike Playwright's page.request client.
        assert student.evaluate("""async id => (await fetch('/api/library/'+id, {
            method:'PATCH', headers:{'Content-Type':'application/json'},
            body:JSON.stringify({is_published:false})})).status""", resource) in {401,403,404}
        tutor.reload(wait_until="domcontentloaded")
        with tutor.expect_response(lambda r: urlsplit(r.url).path == f"/api/library/{resource}" and r.request.method=="PATCH") as pending:
            tutor.get_by_role("button", name="Hide from students", exact=True).click()
        assert pending.value.status == 200
        django("hidden",resource)
        library(student,False)
        assert student.evaluate("async path => (await fetch(path,{redirect:'manual'})).status",latest) in {401,403,404}
        print("PASS: unpublished worksheet disappears and its previous URL denies the signed-in student.", flush=True)

        admin = new_page(browser)
        admin.context.add_cookies([{
            "name":staff["name"],"value":staff["session"],"url":ORIGIN,
            "httpOnly":True,"secure":True,"sameSite":"Lax",
        }])
        change = f"{ORIGIN}/admin/content/libraryresource/{resource}/change/"
        assert admin.goto(change,wait_until="domcontentloaded").status == 200
        admin.locator('[name="is_published"]').check(force=True)
        with admin.expect_response(lambda r: r.url == change and r.request.method == "POST") as saved:
            admin.locator('input[name="_save"]').click()
        assert saved.value.status in {302,303}
        django("published",resource)
        library(student,True)
        download(student)
        print("PASS: actual Django Admin publication re-enabled the same file, and the student downloaded identical bytes.", flush=True)

        anonymous = new_page(browser)
        anonymous.goto(ORIGIN+"/login",wait_until="domcontentloaded")
        assert anonymous.evaluate("async path => (await fetch(path,{redirect:'manual'})).status",latest) in {0,401,403,404}
        print("PASS: anonymous direct download denied. No email, real payment or deployment.", flush=True)
        browser.close()


if __name__ == "__main__":
    try:
        test()
    except Exception as error:
        spots = [f"{s.name}:{s.lineno}" for s in traceback.extract_tb(error.__traceback__)
                 if s.filename.endswith("journey.py")]
        print(f"BLOCK: {type(error).__name__} in {', '.join(spots)}. No session data logged.",flush=True)
        sys.exit(1)
