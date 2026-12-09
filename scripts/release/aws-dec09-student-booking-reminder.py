"""Verify the deployed worker sends exactly one marker for an isolated paid class reminder."""
import os
import re
import runpy
import time

qa = runpy.run_path("scripts/release/aws-live-student-acceptance.py")
qa["fixture"].__globals__["FIXTURE"] = "scripts/release/aws-dec09-booking-reminder-fixture.sh"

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
    started = False
    try:
        student = qa["provision"](admin, "amaris-live", created)
        started = True
        slot = int(re.search(r"QA_SLOT_ID:(\d+)", fixture("prepare")).group(1))
        checkout = need(request(api + "/student/live-classes/checkout/", method="POST", headers=student,
                                payload={"slot_id": slot, "topic": "AWS synthetic booking reminder " + run,
                                         "idempotency_key": "reminder-" + run, "payment_provider": "payfast"}),
                        201, "Sandbox reminder booking checkout")
        reference = checkout["booking_reference"]
        assert re.fullmatch(r"[A-Za-z0-9-]{8,100}", reference)
        with qa["sync_playwright"]() as playwright:
            browser = playwright.chromium.launch(executable_path=os.environ["CHROME"], args=["--no-sandbox"])
            try:
                qa["hosted_payment"](browser, checkout, "250.00")
            finally:
                browser.close()
        status_url = api + "/student/live-classes/bookings/" + reference + "/"
        qa["poll"](lambda: request(status_url, headers=student), lambda state: state["status"] == "confirmed",
                   "Sandbox verified class booking")
        for _ in range(12):
            if "QA_CONFIRMATION:sent" in fixture("state", reference):
                break
            time.sleep(9)
        else:
            raise AssertionError("Sandbox booking confirmation worker marker was not set")
        fixture("prime", reference)
        for _ in range(12):
            sent = re.search(r"QA_REMINDER:(\d+)", fixture("state", reference))
            if sent:
                break
            time.sleep(10)
        else:
            raise AssertionError("No booking reminder marker from deployed worker")
        print("PASS: deployed worker sent a reminder for the synthetic paid booking to the approved test alias.", flush=True)
        time.sleep(75)
        assert "QA_REMINDER:" + sent.group(1) in fixture("state", reference)
        print("PASS: reminder timestamp did not change across another one-minute schedule interval.", flush=True)
    finally:
        try:
            if started:
                fixture("cleanup")
        finally:
            for id_ in created:
                assert request(auth + "/admin/users/" + id_, method="DELETE", headers=admin)[0] in (200, 204)
            if created:
                print("PASS: disposable staging Auth identity removed.", flush=True)

if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        safe = str(error) if isinstance(error, (AssertionError, RuntimeError)) else type(error).__name__
        print("Reminder acceptance stopped:", safe, flush=True)
        raise SystemExit(1) from None
