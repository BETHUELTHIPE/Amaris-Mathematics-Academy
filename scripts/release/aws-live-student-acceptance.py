"""Run real sandbox PayFast checkout and private staging workflows with disposable accounts."""
import base64
import html
import json
import os
import re
import secrets
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlsplit, urlunsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from playwright.sync_api import Error as BrowserError, sync_playwright

PROJECT = "atyhhjwwxgzeurnwayay"
AUTH = f"https://{PROJECT}.supabase.co/auth/v1"
SITE = "https://16.171.164.5"
API = SITE + "/api/v1"
GATEWAY = "https://sandbox.payfast.co.za/eng/process"
RUN = os.environ["GITHUB_RUN_ID"] + "-" + os.environ["GITHUB_RUN_ATTEMPT"]
SLUG = "amaris-qa-" + RUN
MAILBOX = "bethuelmoukangwe8"
PUBLIC = os.environ["QA_PUBLIC_KEY"]
FIXTURE = "scripts/release/aws-live-student-fixture.sh"


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def request(url, *, method="GET", headers=None, payload=None):
    headers = dict(headers or {})
    if isinstance(payload, dict):
        headers["Content-Type"] = "application/json"
        payload = json.dumps(payload).encode()
    req = Request(url, data=payload, method=method, headers=headers)
    try:
        with build_opener(NoRedirect()).open(req, timeout=18) as reply:
            return reply.status, dict(reply.headers), reply.read(2_000_000)
    except HTTPError as error:
        return error.code, {}, b""


def need(call, status, operation):
    assert call[0] == status, f"{operation}: HTTP {call[0]}, expected {status}"
    return json.loads(call[2])


def fixture(action, *args):
    run = subprocess.run(
        ["bash", "deploy/aws/ecs/run-on-host.sh", "i-02855f007d15af597", FIXTURE, action, RUN, *args],
        text=True, capture_output=True, timeout=155,
    )
    for line in run.stdout.splitlines():
        if line.startswith(("PASS:", "QA_", "Booking omitted", "Disposed", "Test media cleanup")):
            print(line, flush=True)
    if run.returncode:
        safe = [line for line in (run.stdout + run.stderr).splitlines()
                if re.search(r"(?:AssertionError|AttributeError|FieldError|ValueError|AccessDenied|Forbidden|ReadTimeout|botocore\.exceptions|ValidationError|Intrinsic task script)", line)]
        for line in safe[-5:]:
            print(re.sub(r"(https?://\S+|\b[\w.+-]+@[\w.-]+)", "[redacted]", line)[:300], flush=True)
        raise RuntimeError("AWS staging fixture operation failed: " + action)
    return run.stdout


def purge_test_media():
    bucket = "amaris-mathematics-academy-media-stage-110156539003-eu-north-1"
    target = "academy-media/videos/staging/" + SLUG + ".mp4"
    base = ["aws", "s3api"]
    common = ["--bucket", bucket, "--expected-bucket-owner", "110156539003"]
    rows = subprocess.run(base + ["list-object-versions", *common, "--prefix", target],
                          capture_output=True, text=True, timeout=30)
    if rows.returncode:
        print("Version cleanup could not be verified with the staging runner role.", flush=True)
        return
    document = json.loads(rows.stdout)
    versions = document.get("Versions", []) + document.get("DeleteMarkers", [])
    for item in versions:
        if item.get("Key") == target:
            deleted = subprocess.run(
                base + ["delete-object", *common, "--key", target, "--version-id", item["VersionId"]],
                capture_output=True, timeout=30,
            )
            if deleted.returncode:
                print("The staging runner could not remove an exact test object version.", flush=True)
                return
    print("PASS: any versions of the disposable playback object were removed.", flush=True)


def provision(admin, alias, created):
    email = MAILBOX + "+" + alias + "-" + RUN + "@gmail.com"
    password = secrets.token_urlsafe(44) + "!9aA"
    created_response = request(AUTH + "/admin/users", method="POST", headers=admin, payload={
        "email": email, "password": password, "email_confirm": True,
        "user_metadata": {"first_name": "Acceptance", "last_name": "Student"},
    })
    assert created_response[0] in (200, 201), f"Staging test user creation HTTP {created_response[0]}"
    user = json.loads(created_response[2])
    uid = user["id"]
    assert re.fullmatch(r"[0-9a-f-]{36}", uid) and user["email"].lower() == email
    created.append(uid)
    session = need(request(AUTH + "/token?grant_type=password", method="POST", headers={"apikey": PUBLIC},
                           payload={"email": email, "password": password}), 200, "Test password login")
    assert session["user"]["email_confirmed_at"] and session["user"]["id"] == uid
    return {"Authorization": "Bearer " + session["access_token"]}


def hosted_payment(browser, checkout, amount):
    assert checkout["gateway_url"] == GATEWAY
    fields = checkout["fields"]
    assert fields["notify_url"] == API + "/payfast/itn/"
    assert fields["amount"] == amount and re.fullmatch(r"[0-9a-f]{32}", fields["signature"])
    page = browser.new_page()
    try:
        form = "".join(f'<input type="hidden" name="{html.escape(name)}" value="{html.escape(value)}">'
                       for name, value in fields.items())
        page.set_content('<form method="post" action="' + GATEWAY + '">' + form + '<button>Open test checkout</button></form>')
        page.get_by_role("button", name="Open test checkout").click(no_wait_after=True, timeout=30000)
        page.wait_for_url(lambda url: urlsplit(url).hostname == "sandbox.payfast.co.za", wait_until="domcontentloaded", timeout=75000)
        page.get_by_text("Complete Payment", exact=True).wait_for(timeout=25000)
        print("PASS: reached the official PayFast Sandbox completion screen.", flush=True)
        page.get_by_text("Complete Payment", exact=True).click(no_wait_after=True, timeout=30000)
        page.get_by_text("Your payment was successful!", exact=False).wait_for(timeout=70000)
        print("PASS: PayFast Sandbox confirmed that its test wallet payment succeeded.", flush=True)
    except BrowserError:
        print("PayFast Sandbox browser checkpoint:", urlsplit(page.url).hostname or "local",
              urlsplit(page.url).path, flush=True)
        raise RuntimeError("PayFast Sandbox completion could not be reached with the expected UI.") from None
    finally:
        page.close()


def poll(read, accepted, description, seconds=190):
    until = time.monotonic() + seconds
    while time.monotonic() < until:
        status = read()
        if status[0] == 200:
            value = json.loads(status[2])
            if accepted(value):
                return value
        time.sleep(5)
    raise RuntimeError("No verified state from " + description)


def verify_video(lesson, other):
    playback = lesson["lesson"]["video"]["playback_url"]
    parsed = urlsplit(playback)
    assert parsed.scheme == "https" and parsed.hostname and parsed.hostname.endswith(".amazonaws.com")
    assert parsed.query and "X-Amz-Expires=600" in parsed.query
    ranged = request(playback, headers={"Range": "bytes=0-31"})
    assert ranged[0] == 206 and ranged[2][4:8] == b"ftyp", "Paid playback did not return MP4 byte ranges."
    unsigned = urlunsplit((parsed.scheme, parsed.netloc, parsed.path, "", ""))
    assert request(unsigned, headers={"Range": "bytes=0-31"})[0] in (403, 404)
    lesson_path = API + "/student/lessons/" + SLUG + "/fixture-lesson/"
    assert request(lesson_path, headers=other)[0] == 404
    assert request(lesson_path)[0] == 401
    print("PASS: only the paid student could obtain and use the signed MP4 byte-range URL.", flush=True)


def invoice(path, owner, other):
    paid = request(API + path, headers=owner)
    assert paid[0] == 200 and paid[2].startswith(b"%PDF-"), "Private invoice PDF could not be downloaded."
    assert request(API + path, headers=other)[0] == 404
    print("PASS: a private invoice PDF was issued and another verified student was denied access.", flush=True)


def course_journey(browser, owner, other):
    lesson_path = API + "/student/lessons/" + SLUG + "/fixture-lesson/"
    assert request(lesson_path, headers=owner)[0] == 404
    checkout = need(request(API + "/student/checkout/", method="POST", headers=owner,
                            payload={"course_slug": SLUG, "idempotency_key": "course-" + RUN}), 201, "Course checkout")
    reference = checkout["payment_reference"]
    assert re.fullmatch(r"PF-[a-z0-9-]+", reference) and checkout["status"] == "pending"
    print("Synthetic course payment reference:", reference, flush=True)
    try:
        hosted_payment(browser, checkout, "5.00")
        paid = poll(lambda: request(f"{API}/student/payments/{reference}/", headers=owner),
                    lambda result: result["status"] == "paid" and result["paid_at"] and result["enrollment_status"] == "active",
                    "PayFast course ITN and enrollment")
        assert paid["course_slug"] == SLUG
        print("PASS: PayFast Sandbox ITN settled the course and activated enrollment.", flush=True)
        invoice(f"/student/orders/{reference}/invoice/", owner, other)
        verify_video(need(request(lesson_path, headers=owner), 200, "Paid lesson"), other)
        until = time.monotonic() + 115
        while time.monotonic() < until:
            if "QA_RECEIPT:sent" in fixture("payment-state", reference):
                print("PASS: Celery delivered the invoice email to the test SMTP relay.", flush=True)
                break
            time.sleep(8)
        else:
            raise RuntimeError("The payment email outbox remained pending.")
    finally:
        fixture("payment-state", reference)


def booking_journey(browser, slot, owner, other):
    checkout = need(request(API + "/student/live-classes/checkout/", method="POST", headers=owner,
                            payload={"slot_id":slot, "topic":"AWS staging acceptance homework", "idempotency_key":"booking-"+RUN,
                                     "payment_provider":"payfast"}), 201, "Live-class checkout")
    reference = checkout["booking_reference"]
    assert checkout["test_mode"] is True and checkout["status"] == "pending_payment"
    print("Synthetic booking reference:", reference, flush=True)
    hosted_payment(browser, checkout, "250.00")
    booking_path = "/student/live-classes/bookings/" + reference + "/"
    poll(lambda: request(API + booking_path, headers=owner),
         lambda result: result["status"] == "confirmed" and result["invoice_ready"],
         "PayFast booking ITN")
    print("PASS: PayFast Sandbox ITN confirmed the live-class booking.", flush=True)
    invoice(booking_path + "invoice/", owner, other)
    fixture("assign-homework", reference)
    target = API + booking_path + "homework/"
    initial = need(request(target, headers=owner), 200, "Homework state")
    assert initial["assigned"] and not initial["submitted"] and request(target, headers=other)[0] == 404
    boundary = secrets.token_hex(16)
    pdf = b"%PDF-1.4\nAmaris staging homework fixture\n%%EOF\n"
    uploaded = (f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"staging-homework.pdf\"\r\n"
                "Content-Type: application/pdf\r\n\r\n").encode() + pdf + f"\r\n--{boundary}--\r\n".encode()
    result = need(request(target, method="POST", headers={**owner, "Content-Type":"multipart/form-data; boundary="+boundary},
                          payload=uploaded), 201, "Student homework upload")
    assert result["submitted"] and result["filename"] == "staging-homework.pdf"
    print("PASS: the signed-in student submitted homework and another student was denied access.", flush=True)
    until = time.monotonic() + 345
    while time.monotonic() < until:
        state = fixture("booking-state", reference)
        if "QA_HOMEWORK:replicated" in state and "QA_BOOKING_MAIL:all" in state:
            print("PASS: Celery copied homework to Supabase and sent separate booking emails.", flush=True)
            return
        time.sleep(10)
    raise RuntimeError("The live homework backup or booking email markers remained pending.")


def main():
    assert PUBLIC and os.environ["SUPABASE_ACCESS_TOKEN"]
    rows = need(request(f"https://api.supabase.com/v1/projects/{PROJECT}/api-keys?reveal=true",
                        headers={"Authorization":"Bearer " + os.environ["SUPABASE_ACCESS_TOKEN"]}), 200, "Staging key permission")
    key = next(row["api_key"] for row in rows if row.get("name") == "service_role" and row.get("api_key","").startswith("eyJ"))
    admin = {"apikey":key, "Authorization":"Bearer " + key}
    created = []
    failures = []
    started = False
    try:
        owner = provision(admin, "amaris-live", created)
        other = provision(admin, "amaris-other", created)
        print("PASS: disposable verified students authenticated to staging.", flush=True)
        with tempfile.TemporaryDirectory() as folder:
            file = Path(folder) / "lesson.mp4"
            subprocess.run(["ffmpeg","-loglevel","error","-f","lavfi","-i","color=c=navy:s=160x90:r=10","-t","1",
                            "-c:v","libx264","-pix_fmt","yuv420p","-movflags","+faststart",str(file)], check=True)
            encoded = base64.urlsafe_b64encode(file.read_bytes()).decode().rstrip("=")
            started = True
            slot = int(re.search(r"QA_SLOT_ID:(\d+)", fixture("prepare", encoded)).group(1))
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(executable_path=os.environ["CHROME"], args=["--no-sandbox"])
            try:
                for label, verify in (("course", lambda: course_journey(browser, owner, other)),
                                      ("booking", lambda: booking_journey(browser, slot, owner, other))):
                    if label == "booking" and not slot:
                        failures.append("Booking receipt could not be directed only to approved test recipients.")
                        continue
                    try:
                        verify()
                    except Exception as error:
                        message = str(error) if isinstance(error, (AssertionError, RuntimeError)) else type(error).__name__
                        print("FAIL " + label + ": " + message, flush=True)
                        failures.append(label + " acceptance failed")
            finally:
                browser.close()
    finally:
        try:
            if started:
                try:
                    fixture("cleanup")
                finally:
                    purge_test_media()
        finally:
            for uid in created:
                assert request(AUTH + "/admin/users/" + uid, method="DELETE", headers=admin)[0] in (200, 204)
            if created:
                print("PASS: disposable staging Auth users were removed.", flush=True)
    if failures:
        raise RuntimeError("; ".join(failures))


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        print("Acceptance stopped:", str(error) if isinstance(error,(AssertionError,RuntimeError)) else type(error).__name__, flush=True)
        sys.exit(1)
