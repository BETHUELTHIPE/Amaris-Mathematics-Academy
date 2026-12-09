"""Pay for an isolated video request through PayFast Sandbox and verify private playback."""
import base64
import json
import os
import re
import runpy
import time
from pathlib import Path

qa = runpy.run_path("scripts/release/aws-live-student-acceptance.py")
qa["fixture"].__globals__["FIXTURE"] = "scripts/release/aws-dec09-video-request-fixture.sh"

def main():
    request, need, fixture = (qa[key] for key in ("request", "need", "fixture"))
    run, api, auth = (qa[key] for key in ("RUN", "API", "AUTH"))
    version = need(request(qa["SITE"] + "/health/version/"), 200, "AWS staging version")
    assert version.get("git_sha") == os.environ["EXPECTED_STAGING_SHA"], "Unexpected staging release SHA"
    print("PASS: AWS staging release SHA matches the pinned artifact.", flush=True)
    assert qa["PUBLIC"] and os.environ["SUPABASE_ACCESS_TOKEN"]
    rows = need(request(f"https://api.supabase.com/v1/projects/{qa['PROJECT']}/api-keys?reveal=true",
                        headers={"Authorization": "Bearer " + os.environ["SUPABASE_ACCESS_TOKEN"]}),
                200, "Staging key permission")
    key = next(row["api_key"] for row in rows if row.get("name") == "service_role" and row.get("api_key", "").startswith("eyJ"))
    admin = {"apikey": key, "Authorization": "Bearer " + key}
    created = []
    fixture_started = False
    root = api + "/student/video-requests/"
    try:
        owner = qa["provision"](admin, "amaris-video-qa", created)
        other = qa["provision"](admin, "amaris-video-other-qa", created)
        boundary = "amarisVideoFixture" + run
        form = {
            "programme": "caps", "subject": "mathematics", "level": "Grade 12",
            "topic": "AWS staging synthetic video " + run, "request_type": "chapter_topic",
            "instructions": "Please explain a synthetic worked example on differentiation.",
            "explanation_style": "Worked examples", "preferred_duration_minutes": "60",
            "idempotency_key": "video-e2e-" + run,
        }
        raw = "".join(f'--{boundary}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n' for k, v in form.items())
        raw += (f'--{boundary}\r\nContent-Disposition: form-data; name="documents"; filename="test.pdf"\r\n'
                f'Content-Type: application/pdf\r\n\r\n%PDF-1.4\nAmaris synthetic example\n%%EOF\r\n--{boundary}--\r\n')
        fixture_started = True
        checkout = need(request(root + "checkout/", method="POST", headers={
            **owner, "Content-Type": "multipart/form-data; boundary=" + boundary,
        }, payload=raw.encode()), 201, "Private video request checkout")
        reference = checkout["request_reference"]
        assert re.fullmatch(r"[A-Za-z0-9-]{8,100}", reference)
        path = root + reference + "/"
        status = need(request(path, headers=owner), 200, "Pending video request")
        assert status["status"] == "pending_payment" and status["document_count"] == 1 and not status["video"]
        assert request(path + "video/", headers=owner)[0] == 404
        print("PASS: submitted one private supporting PDF and verified that an unpaid video is unavailable.", flush=True)
        with qa["sync_playwright"]() as playwright:
            browser = playwright.chromium.launch(executable_path=os.environ["CHROME"], args=["--no-sandbox"])
            try:
                qa["hosted_payment"](browser, checkout, "450.00")
            finally:
                browser.close()
        for _ in range(12):
            result = need(request(path, headers=owner), 200, "Sandbox video settlement and queue")
            if result["status"] == "queued" and result["ticket_number"] and result["invoice_ready"]:
                break
            time.sleep(17)
        else:
            raise AssertionError("Verified sandbox video queue and invoice did not appear")
        assert not result["video"]
        qa["invoice"]("/student/video-requests/" + reference + "/invoice/", owner, other)
        movie = base64.b64decode(Path("scripts/release/fixtures/student-acceptance-mp4.base64").read_text())
        assert movie[4:8] == b"ftyp"
        fixture("fulfil", reference, base64.urlsafe_b64encode(movie).decode().rstrip("="))
        result = need(request(path, headers=owner), 200, "Ready paid video request")
        assert result["status"] == "ready" and result["video"]["direct_download_url"] == "/api/v1/student/video-requests/" + reference + "/video/"
        code, headers, received = request(path + "video/", headers=owner)
        assert code == 200 and received == movie
        assert "no-store" in {k.lower():v for k,v in headers.items()}.get("cache-control", "")
        assert request(path + "video/", headers=other)[0] == 404
        assert request(path + "video/")[0] in (401, 403)
        print("PASS: paid owner received the exact private MP4 bytes; different and unsigned users were denied.", flush=True)
        for _ in range(14):
            if "QA_READY_MAIL:sent" in fixture("state", reference):
                print("PASS: deployed worker marked the fixture's ready notification sent to the authorized test inbox alias.", flush=True)
                break
            time.sleep(14)
        else:
            raise AssertionError("Ready notification worker marker did not appear")
    finally:
        try:
            if fixture_started:
                fixture("cleanup")
        finally:
            for id_ in created:
                assert request(auth + "/admin/users/" + id_, method="DELETE", headers=admin)[0] in (200, 204)
            if created:
                print("PASS: both disposable staging Auth users were removed.", flush=True)

if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        safe = str(error) if isinstance(error, (AssertionError, RuntimeError)) else type(error).__name__
        print("Video acceptance stopped:", safe, flush=True)
        raise SystemExit(1) from None
