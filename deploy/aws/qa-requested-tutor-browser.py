"""Browser application candidate with isolated ledger and one guarded real test object."""
import hashlib
import json
import os
import re
import subprocess
import sys
import traceback
import uuid
from pathlib import Path
from urllib.parse import parse_qs, unquote, urljoin, urlsplit

import boto3
from botocore.exceptions import ClientError
from playwright.sync_api import expect, sync_playwright


ACCOUNT = "110156539003"
REGION = "eu-north-1"
BUCKET = f"amaris-mathematics-academy-media-stage-{ACCOUNT}-{REGION}"
S3_HOST = f"{BUCKET}.s3.{REGION}.amazonaws.com"
ORIGIN = "https://16.171.164.5"
APP = "http://127.0.0.1:3101"
ADMIN = "http://127.0.0.1:8100"
TEMP = Path(os.environ["RUNNER_TEMP"])
FIXTURE = TEMP / "qa-request-film.mp4"
JOURNAL = TEMP / "qa-request-film.json"

s3 = boto3.client("s3", region_name=REGION)

def assert_account():
    assert boto3.client("sts", region_name=REGION).get_caller_identity()["Account"] == ACCOUNT

def test():
    assert_account()
    assert s3.get_bucket_versioning(Bucket=BUCKET, ExpectedBucketOwner=ACCOUNT).get("Status") == "Enabled"
    assert json.loads(Path(os.environ["QA_DATA_FILE"]).read_text()) == {"actors_seeded": True}
    request_id = None
    size = FIXTURE.stat().st_size
    assert size == 130 * 1024 * 1024
    with FIXTURE.open("rb") as file:
        digest = hashlib.file_digest(file, "sha256").hexdigest()
    with FIXTURE.open("rb") as file:
        prefix = file.read(131072)
    approved = {}
    allowed_parts = {}
    rejected_second = [False]
    hop = [0]
    checkout_references = []

    def forward(route):
        """Keep the exact CORS origin while sending ALL academy HTTP to isolated loopback."""
        url = urlsplit(route.request.url)
        assert url.scheme == "https" and url.netloc == urlsplit(ORIGIN).netloc
        headers = {**route.request.all_headers(), "host": url.netloc, "x-forwarded-host": url.netloc,
                   "x-forwarded-proto": "https", "x-forwarded-port": "443"}
        target = APP + url.path + ("?" + url.query if url.query else "")
        is_checkout = url.path.rstrip("/") == "/api/video-requests/checkout" and route.request.method == "POST"
        if is_checkout:
            print("Candidate browser POST reached checkout proxy.", flush=True)
        try:
            result = route.fetch(url=target, headers=headers, max_redirects=0, timeout=20000)
        except Exception as exc:
            if is_checkout:
                print(f"Checkout proxy transport error: {type(exc).__name__}", flush=True)
            route.abort("failed")
            return
        hop[0] += 1
        if is_checkout:
            print(f"Candidate browser request checkout: HTTP {result.status}", flush=True)
            if result.status >= 400:
                try:
                    detail = result.json().get("detail", "")
                except Exception:
                    detail = ""
                category = {
                    "Cross-site video requests are not allowed.": "origin",
                    "Log in with a verified student account to request a video.": "auth",
                    "Your student session has expired. Please log in again.": "session",
                    "We could not create the video request. Check the form and files, then try again.": "validation",
                }.get(detail, "other")
                print(f"Checkout rejection category: {category}.", flush=True)
            if result.status == 201:
                reply = result.json()
                fields = reply.get("fields", {})
                required = ("merchant_id", "merchant_key", "m_payment_id", "item_name", "amount", "signature", "return_url", "cancel_url", "notify_url")
                required_ok = all(isinstance(fields.get(key), str) and bool(fields[key].strip()) for key in required)
                schemes_ok = all(urlsplit(fields.get(key, "")).scheme == "https" and urlsplit(fields.get(key, "")).hostname == "video-checkout-qa.example.test"
                                 for key in ("return_url", "cancel_url", "notify_url"))
                host_ok = reply.get("gateway_url") == "https://sandbox.payfast.co.za/eng/process"
                signature_ok = bool(re.fullmatch(r"[a-f0-9]{32}", fields.get("signature", ""), flags=re.I))
                print(f"Checkout payload gates: required={required_ok}, QA HTTPS URLs={schemes_ok}, sandbox={host_ok}, signature shape={signature_ok}.", flush=True)
                assert required_ok and schemes_ok and host_ok and signature_ok
                checkout_references.append(reply["request_reference"])
                if len(checkout_references) == 2:
                    assert checkout_references[0] == checkout_references[1]
                    print("PASS: loss after Django saved checkout retried the identical reference.", flush=True)
                if len(checkout_references) == 1:
                    # Lose the first response only after Django has persisted checkout.
                    route.abort("failed")
                    return
        if url.path == "/api/tutor-videos" and route.request.method == "POST":
            action = route.request.post_data_json.get("action")
            print(f"Candidate {action}: HTTP {result.status}", flush=True)
            if action == "request-multipart-start":
                assert result.status == 201
                ticket_shape = result.json()
                assert ticket_shape["part_size"] == 32 * 1024 * 1024 and ticket_shape["part_count"] == 5
            if action == "request-multipart-sign-parts":
                assert result.status == 200
                for part in result.json().get("parts", []):
                    signed = urlsplit(part["url"])
                    query = parse_qs(signed.query)
                    key = unquote(signed.path.lstrip("/"))
                    upload = query.get("uploadId", [""])[0]
                    number = int(query.get("partNumber", ["0"])[0])
                    signed_headers = query.get("X-Amz-SignedHeaders", [""])[0].split(";")
                    assert signed.scheme == "https" and signed.netloc == S3_HOST
                    assert re.fullmatch(rf"academy-media/videos/requests/{request_id.hex}/[a-f0-9]{{32}}\.mp4", key)
                    assert upload and len(upload) <= 1024 and number == part["part_number"]
                    assert 1 <= number <= 5 and "content-length" in signed_headers
                    if not approved:
                        assert not JOURNAL.exists()
                        try:
                            s3.head_object(Bucket=BUCKET, Key=key, ExpectedBucketOwner=ACCOUNT)
                        except ClientError as exc:
                            assert exc.response["Error"]["Code"] in {"404", "NotFound", "NoSuchKey"}
                        else:
                            raise AssertionError("The generated multipart QA key was not empty")
                        record = {"key": key, "id": str(request_id), "sha256": digest, "upload": upload}
                        staging = JOURNAL.with_suffix(".partial")
                        staging.write_text(json.dumps(record))
                        staging.chmod(0o600)
                        staging.replace(JOURNAL)
                        approved.update(key=key, upload=upload)
                    assert (key, upload) == (approved["key"], approved["upload"])
                    allowed_parts[number] = allowed_parts.get(number, 0) + 1
            if action == "request-multipart-complete":
                assert result.status == 200 and result.json()["status"] == "review"
                assert set(allowed_parts) == set(range(1,6)) and allowed_parts[2] >= 2
                assert rejected_second[0]
        route.fulfill(response=result)

    def protect_upload(route):
        url = urlsplit(route.request.url)
        if url.hostname and (url.hostname == "payfast.co.za" or url.hostname.endswith(".payfast.co.za")):
            route.abort()
        elif route.request.method == "PUT":
            args = parse_qs(url.query)
            number = int(args.get("partNumber", ["0"])[0])
            if (url.netloc != S3_HOST or unquote(url.path.lstrip("/")) != approved.get("key")
                    or args.get("uploadId") != [approved.get("upload")] or number not in allowed_parts):
                route.abort()
            elif number == 2 and not rejected_second[0]:
                rejected_second[0] = True
                print("QA drops one signed part to verify retry with a fresh signed URL.", flush=True)
                route.abort("failed")
            else:
                route.continue_()
        else:
            route.continue_()

    def ctx(browser):
        context = browser.new_context(viewport={"width":390,"height":844}, service_workers="block")
        context.route("**/*", protect_upload)
        context.route(ORIGIN + "/**", forward)
        context.set_default_timeout(18000)
        return context

    def signin(browser, role, *, is_tutor=False):
        context = ctx(browser)
        page = context.new_page()
        page.goto(ORIGIN + ("/tutor/login" if is_tutor else "/login?next=%2Fdashboard"), wait_until="domcontentloaded")
        form = page.locator('form:has(input[name="password"])')
        form.locator('input[name="email"]').fill(os.environ[f"{role}_QA_EMAIL"])
        form.locator('input[name="password"]').fill(os.environ[f"{role}_QA_PASSWORD"])
        form.get_by_role("button", name="Sign in to tutor dashboard" if is_tutor else "Log in securely").click()
        page.wait_for_url(ORIGIN + ("/tutor/dashboard" if is_tutor else "/dashboard"), timeout=25000)
        print(f"PASS: browser signed in as {role.lower()} fixture.", flush=True)
        return page

    with sync_playwright() as p:
        browser = p.chromium.launch(env={k: os.environ[k] for k in ("PATH","HOME","LANG","LC_ALL","TZ","TMPDIR") if k in os.environ})
        buyer = signin(browser, "OWNER")
        buyer.goto(ORIGIN + "/request-a-video", wait_until="domcontentloaded")
        buyer.on("pageerror", lambda exc: print("Checkout browser script error observed.", flush=True))
        buyer.on("requestfailed", lambda req: print("Checkout browser request failed.", flush=True)
                 if urlsplit(req.url).path.rstrip("/") == "/api/video-requests/checkout" else None)
        form = buyer.locator('form:has(select[name="request_type"])')
        submit = form.get_by_role("button", name="Review secure payment")
        expect(submit).to_be_enabled(timeout=25000)
        selected = (("programme","caps"), ("subject","mathematics"), ("level","Grade 12"),
                    ("topic","__custom__"), ("request_type","chapter_topic"))
        for name, value in selected:
            control = form.locator(f'select[name="{name}"]')
            expect(control).to_be_enabled()
            control.select_option(value)
            expect(control).to_have_value(value)
        for name, value in selected:
            expect(form.locator(f'select[name="{name}"]')).to_have_value(value)
        form.locator('input[name="customTopic"]').fill("Synthetic tutor-requested lesson")
        form.locator('textarea[name="instructions"]').fill("Synthetic test material only.")
        form.locator('input[name="documents"]').set_input_files({
            "name": "qa-support.pdf", "mimeType": "application/pdf",
            "buffer": b"%PDF-1.4\nsynthetic QA document\n%%EOF",
        })
        form.evaluate("""form => {
            window.qaVideoSubmitCount=0;
            form.addEventListener("submit", () => window.qaVideoSubmitCount++, true);
        }""")
        def browser_state():
            return form.evaluate("""form => ({
                secure: window.isSecureContext, uuid: typeof crypto.randomUUID, digest: typeof crypto.subtle?.digest,
                invalid: Array.from(form.querySelectorAll(":invalid"), el => el.name || el.tagName),
                submissions: window.qaVideoSubmitCount,
                alert: (() => {
                    const note = form.querySelector('[role=alert]')?.textContent ?? "";
                    if (!note) return "none";
                    if (/failed to fetch|network/i.test(note)) return "transport";
                    if (/crypto|digest|randomUUID/i.test(note)) return "crypto";
                    if (/session|log in/i.test(note)) return "auth";
                    if (/could not create|not allowed|choose/i.test(note)) return "validation";
                    return "other";
                })(),
            })""")
        print(f"Checkout form before first click: {browser_state()}", flush=True)
        submit = form.get_by_role("button", name="Review secure payment")
        submit.click()
        try:
            expect(form.get_by_role("alert")).to_be_visible(timeout=25000)
        except Exception:
            print(f"Checkout after first click: {browser_state()}", flush=True)
            raise
        print(f"Checkout first attempt before retry: {browser_state()}", flush=True)
        submit.click()
        try:
            expect(buyer.get_by_role("heading", name="Confirm your requested video")).to_be_visible(timeout=25000)
        except Exception:
            print(f"Checkout after retry: {browser_state()}", flush=True)
            raise
        hosted = buyer.locator('form:has(input[name="m_payment_id"])')
        action = urlsplit(hosted.get_attribute("action"))
        assert (action.scheme, action.netloc, action.path) == ("https","sandbox.payfast.co.za","/eng/process")
        reference = hosted.locator('input[name="m_payment_id"]').get_attribute("value")
        assert re.fullmatch(r"[A-Za-z0-9_-]{1,120}", reference)
        assert hosted.locator('input[name="amount"]').get_attribute("value") == "450.00"
        assert checkout_references == [reference, reference]
        print("PASS: student sent a real frontend request with a private attachment; sandbox checkout staged at R450.", flush=True)
        # Do not navigate to the provider; exercise the app's verified-callback handler
        # using the labelled synthetic adapter against the isolated request only.
        synthetic = subprocess.run([
            "docker", "exec", "-e", "QA_MODE=assign", "-e", "QA_REFERENCE", "-e", "OWNER_QA_ID", "-e",
            "TUTOR_QA_EMAIL", "student-e2e-api", "python", "manage.py", "shell", "-c",
            'exec(open("/tmp/qa-requested-tutor-seed.py").read())',
        ], env={**os.environ, "QA_REFERENCE": reference}, capture_output=True, text=True, timeout=30, check=True)
        payload = json.loads(next(line.removeprefix("QA_DATA ") for line in synthetic.stdout.splitlines() if line.startswith("QA_DATA ")))
        assert payload["reference"] == reference
        request_id = uuid.UUID(payload["request_id"])
        print("PASS: isolated ledger verified pending state, stored file metadata, then processed a synthetic PayFast callback.", flush=True)
        tutor = signin(browser, "TUTOR", is_tutor=True)
        table = tutor.locator("#requested-student-videos")
        upload = table.get_by_label(re.compile("Private MP4 for Synthetic tutor-requested lesson"))
        upload.set_input_files(str(FIXTURE))
        table.get_by_role("button", name="Submit requested video for review").click()
        expect(table.get_by_text(re.compile("Video sent to Amaris for review"))).to_be_visible(timeout=125000)
        assert hop[0] and approved.get("key")
        tutor.reload(wait_until="domcontentloaded")
        expect(table.get_by_text(re.compile("Quality review"))).to_be_visible()
        expect(table.get_by_role("button", name="Submit requested video for review")).to_have_count(0)
        record = subprocess.run([
            "docker", "exec", "-e", "QA_MODE=review", "-e", "QA_REFERENCE", "-e", "QA_REVIEW_KEY",
            "-e", "OWNER_QA_ID", "-e", "TUTOR_QA_EMAIL",
            "student-e2e-api", "python", "manage.py", "shell", "-c",
            'exec(open("/tmp/qa-requested-tutor-seed.py").read())',
        ], env={**os.environ, "QA_REFERENCE": reference, "QA_REVIEW_KEY": approved["key"]},
           capture_output=True, text=True, timeout=30, check=True)
        assert "QA_REVIEW_OK" in record.stdout
        print("PASS: assigned tutor uploaded real private S3 MP4; the same paid request and exact journaled key persisted in review.", flush=True)
        details = f"/request-a-video/confirmation?reference={reference}"
        playback = f"/request-a-video/video?reference={reference}"
        buyer.goto(ORIGIN + details, wait_until="domcontentloaded")
        expect(buyer.locator("video")).to_have_count(0)
        staff = browser.new_context().new_page()
        change_path = f"/admin/content/videorequest/{request_id}/change/"
        first = staff.goto(ADMIN + change_path, wait_until="domcontentloaded")
        assert first.status == 200
        login_location = urlsplit(staff.url)
        assert (login_location.scheme, login_location.netloc, login_location.path) == ("http", "127.0.0.1:8100", "/admin/login/")
        form = staff.locator('form:has(input[name="password"])')
        token = form.locator('input[name="csrfmiddlewaretoken"]').get_attribute("value")
        assert token
        login = staff.request.post(staff.url, form={
            "username": "qa-review", "password": os.environ["QA_STAFF_PASSWORD"],
            "csrfmiddlewaretoken": token, "next": change_path,
        }, headers={"Origin": ADMIN, "Referer": staff.url}, max_redirects=0)
        path_kind = "request-admin" if urlsplit(login.headers.get("location", "")).path == change_path else "other"
        cookie_ok = any(cookie["name"] == "sessionid" for cookie in staff.context.cookies(ADMIN))
        print(f"Django staff login: HTTP {login.status}, redirect={path_kind}, session={cookie_ok}.", flush=True)
        assert login.status in (302, 303) and cookie_ok
        staff_page = staff.goto(ADMIN + change_path, wait_until="domcontentloaded")
        in_editor = urlsplit(staff.url).path == change_path
        print(f"Django staff request editor: HTTP {staff_page.status}, expected editor={in_editor}.", flush=True)
        assert staff_page.status == 200 and in_editor
        link = staff.locator('a[href$="/review-video/"]')
        tab = staff.locator("a,button").filter(has_text=re.compile(r"^\s*Tutor fulfilment\s*$"))
        print(f"Django editor markup: fulfilment tab={tab.count()}, private link attached={link.count()}, visible on entry={link.first.is_visible()}.", flush=True)
        expect(tab.first).to_be_visible(timeout=18000)
        tab.first.click()
        expect(link.first).to_have_text("Watch before approving")
        expect(link.first).to_be_visible(timeout=18000)
        assert link.count() == 1
        print("PASS: private preview is visible in the actual Tutor fulfilment tab.", flush=True)
        preview_url = urljoin(ADMIN + "/", link.get_attribute("href"))
        assert urlsplit(preview_url).netloc == "127.0.0.1:8100"
        preview = staff.request.get(preview_url, headers={"Range":"bytes=0-15"})
        print(f"Django private preview: HTTP {preview.status}.", flush=True)
        assert preview.status == 206 and preview.body() == prefix[:16]
        bounded_preview = staff.request.get(preview_url, headers={"Range":"bytes=0-131071"})
        assert bounded_preview.status == 206 and bounded_preview.body() == prefix
        unauth_preview = browser.new_context().request.get(preview_url, max_redirects=0)
        assert unauth_preview.status in (302, 401, 403, 404)
        print("PASS: authenticated staff preview served the exact bounded video bytes; signed-out preview was denied.", flush=True)

        status_control = staff.locator('select[name="status"]')
        status_control.select_option("ready")
        expect(status_control).to_have_value("ready")
        save = staff.locator('button[name="_save"], input[name="_save"]').last
        details = save.evaluate("""button => {
            const form = button.form;
            return { hasForm: !!form, buttonName: button.name === "_save",
                expectedMethod: form?.method === "post", invalidCount: form?.querySelectorAll(":invalid").length,
                assigned: !!form?.querySelector('[name="assigned_tutor"]')?.value,
                ready: form?.querySelector('[name="status"]')?.value === "ready"};
        }""")
        print(f"Django Save controls: {details}.", flush=True)
        with staff.expect_response(
            lambda response: response.request.method == "POST" and urlsplit(response.url).path == change_path,
            timeout=19000,
        ) as saved:
            save.click()
        saved = saved.value
        save_target = urlsplit(saved.headers.get("location", "")).path
        target = "editor" if save_target == change_path else (
            "list" if save_target == "/admin/content/videorequest/" else "other"
        )
        errors = []
        if saved.status == 200:
            try:
                html = saved.text()
                patterns = {
                    "assigned_tutor": r"Save any tutor reassignment separately|Select a valid choice",
                    "payment": r"A verified positive payment is required|Only server-verified paid requests",
                    "unverified_s3": r"Private S3 could not verify|does not belong to this request|not a verified private MP4",
                    "transition": r"submit the video for review before release",
                    "inline": r"ManagementForm data is missing|TOTAL_FORMS.*missing",
                    "required": r"This field is required",
                }
                errors = [name for name, pattern in patterns.items() if re.search(pattern, html, re.I)]
            except Exception:
                errors = ["unreadable"]
        print(f"Django Save POST: HTTP {saved.status}, redirect={target}, allowlisted errors={errors}.", flush=True)
        ready = subprocess.run([
            "docker", "exec", "-e", "QA_MODE=ready", "-e", "QA_REFERENCE", "-e", "QA_REVIEW_KEY",
            "-e", "OWNER_QA_ID", "-e", "TUTOR_QA_EMAIL",
            "student-e2e-api", "python", "manage.py", "shell", "-c",
            'exec(open("/tmp/qa-requested-tutor-seed.py").read())',
        ], env={**os.environ, "QA_REFERENCE": reference, "QA_REVIEW_KEY": approved["key"]},
           capture_output=True, text=True, timeout=30)
        print(f"Django post-Save ledger Ready={ready.returncode == 0 and 'QA_READY_OK' in ready.stdout}.", flush=True)
        assert ready.returncode == 0 and "QA_READY_OK" in ready.stdout
        print("PASS: staff reviewed private bytes and saved Ready through Django Admin.", flush=True)
        buyer.reload(wait_until="domcontentloaded")
        expect(buyer.get_by_role("heading", name="Your requested video is ready.")).to_be_visible()
        exact = buyer.evaluate("""async path => {
            const r=await fetch(path,{headers:{Range:"bytes=0-131071"}}); const bytes=await r.arrayBuffer();
            const hash=Array.from(new Uint8Array(await crypto.subtle.digest("SHA-256", bytes)), b=>b.toString(16).padStart(2,"0")).join("");
            return [r.status,hash];}""", playback)
        assert exact == [206,hashlib.sha256(prefix).hexdigest()]
        other = signin(browser, "OTHER")
        result = other.evaluate("async path => (await fetch(path)).status", playback)
        assert result == 404
        outsider = ctx(browser).new_page()
        outsider.goto(ORIGIN + "/login", wait_until="domcontentloaded")
        denied = outsider.evaluate("async path => (await fetch(path, {redirect:'manual'})).type", playback)
        assert denied == "opaqueredirect"
        print("PASS: staff review and owner-only ranged access matched the multipart upload; other/anonymous denied.", flush=True)
        browser.close()

def cleanup():
    if not JOURNAL.exists():
        print("No private QA S3 object was authorized.", flush=True)
        return
    assert_account()
    data = json.loads(JOURNAL.read_text())
    uid = uuid.UUID(data["id"])
    assert re.fullmatch(rf"academy-media/videos/requests/{uid.hex}/[a-f0-9]{{32}}\.mp4", data["key"])
    args = {"Bucket":BUCKET,"Key":data["key"],"ExpectedBucketOwner":ACCOUNT}
    try:
        head = s3.head_object(**args)
    except ClientError as exc:
        assert exc.response["Error"]["Code"] in {"404","NotFound","NoSuchKey"}
        try:
            s3.abort_multipart_upload(**args, UploadId=data["upload"])
        except ClientError as aborted:
            assert aborted.response["Error"]["Code"] == "NoSuchUpload"
        print("PASS: exact unfinished multipart session was aborted or already absent.", flush=True)
    else:
        version = head["VersionId"]
        assert version and version != "null"
        obj = s3.get_object(**args, VersionId=version, IfMatch=head["ETag"])
        with obj["Body"] as body:
            assert hashlib.file_digest(body, "sha256").hexdigest() == data["sha256"]
        print("PASS: every completed multipart byte matched the original 130 MiB file.", flush=True)
        s3.delete_object(**args, VersionId=version)
        try:
            s3.head_object(**args, VersionId=version)
        except ClientError as exc:
            assert exc.response["Error"]["Code"] in {"404","NotFound","NoSuchVersion"}
        else:
            raise AssertionError("QA object version not removed.")
    print("PASS: only the exact disposable S3 version was removed.", flush=True)
    JOURNAL.unlink()


if __name__ == "__main__":
    mode = sys.argv[1]
    stage = "isolated candidate requested video" if mode == "test" else "fixture cleanup"
    try:
        {"test":test,"cleanup":cleanup}[mode]()
    except Exception as exc:
        frames = [f"{frame.name}:{frame.lineno}" for frame in traceback.extract_tb(exc.__traceback__)
                  if frame.filename.endswith("qa-requested-tutor-browser.py")]
        print(f"BLOCK: {stage}: {type(exc).__name__} at {', '.join(frames)}; private URLs and credentials are not logged.", flush=True)
        raise SystemExit(1) from None
