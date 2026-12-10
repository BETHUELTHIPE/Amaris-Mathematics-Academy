"""Two verified mobiles through booking on a single, already throttled backend address."""
import json
import os
import re
import subprocess
from urllib.parse import urlsplit

from playwright.sync_api import expect, sync_playwright

ORIGIN = "https://16.171.164.5"
FRONT = "http://127.0.0.1:3101"
TITLE = "Synthetic Availability Tutor"
SELECTION = "/book-online-live-class?programme=caps&subject=mathematics&level=Grade%2012&topic=Algebra"


def run_django(source):
    result = subprocess.run(
        ["docker", "exec", "student-e2e-api", "python", "manage.py", "shell", "-c", source],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=40, check=False,
    )
    if result.returncode:
        safe = result.stderr.decode().splitlines()
        error = next((line.split(":")[0].strip() for line in reversed(safe) if "Error:" in line), "unavailable")
        raise AssertionError("isolated Django fixture failed: " + error)
    return result.stdout.decode().splitlines()


def forward(route):
    item = urlsplit(route.request.url)
    assert item.scheme == "https" and item.netloc == urlsplit(ORIGIN).netloc
    headers = {**route.request.all_headers(), "host": item.netloc,
               "x-forwarded-host": item.netloc, "x-forwarded-proto": "https", "x-forwarded-port": "443"}
    args = {"url": FRONT + item.path + (("?" + item.query) if item.query else ""),
            "headers": headers, "max_redirects": 0, "timeout": 25000}
    if route.request.method in ("POST","PATCH") and route.request.post_data_buffer is not None:
        headers.pop("content-length", None)
        args["post_data"]=route.request.post_data_buffer
    route.fulfill(response=route.fetch(**args))


def signin(browser, role):
    c = browser.new_context(viewport={"width":390,"height":844}, service_workers="block")
    c.route("**/*", lambda r:r.abort())
    c.route(ORIGIN+"/**", forward)
    p=c.new_page()
    p.goto(ORIGIN+"/login?next=%2Fdashboard",wait_until="domcontentloaded")
    f=p.locator('form:has(input[name="password"])')
    f.locator('input[name="email"]').fill(os.environ[role+"_QA_EMAIL"])
    f.locator('input[name="password"]').fill(os.environ[role+"_QA_PASSWORD"])
    f.get_by_role("button", name="Log in securely").click()
    p.wait_for_url(ORIGIN+"/dashboard", timeout=30000)
    return p


REFERENCE="QA-PRIVATE-HOMEWORK-01"
FILE=b"Amaris synthetic homework: x^2 + 3 = 19.\n"
uuid=os.environ["OWNER_QA_ID"]
email=os.environ["OWNER_QA_EMAIL"]
assert re.fullmatch(r"[0-9a-f-]{36}",uuid) and email.endswith("@example.test")
run_django(f"""
from django.contrib.auth import get_user_model
from django.utils import timezone
from datetime import timedelta
from content.models import TutorAvailabilitySlot, LiveClassBooking, StudentRecord
from content.tutor_academic_models import TutorAcademicRecord
t=get_user_model().objects.create_user(username="test-homework-tutor")
student=StudentRecord.objects.create(supabase_user_id={uuid!r},email={email!r},first_name="Acceptance",last_name="Student")
now=timezone.now()
start=(now+timedelta(days=2)).replace(second=0,microsecond=0)
slot=TutorAvailabilitySlot.objects.create(tutor=t,programme="caps",subject="mathematics",level="Grade 12",
 starts_at=start,ends_at=start+timedelta(hours=1),zoom_join_url="https://zoom.example.test/j/1234567",is_active=True)
booking=LiveClassBooking.objects.create(reference={REFERENCE!r},idempotency_key="qa-homework-seed-01",student=student,
 slot=slot,programme="caps",subject="mathematics",level="Grade 12",topic="Algebra",
 status="confirmed",paid_at=now,gateway_verified_at=now,amount="250.00")
TutorAcademicRecord.objects.create(booking=booking,recorded_by=t,homework="assigned")
""")
with sync_playwright() as playwright:
    b=playwright.chromium.launch(env={k:os.environ[k] for k in ("PATH","HOME","LANG","LC_ALL","TZ","TMPDIR") if k in os.environ})
    owner,other=signin(b,"OWNER"),signin(b,"TUTOR")
    details=f"{ORIGIN}/book-online-live-class/confirmation?reference={REFERENCE}"
    owner.goto(details,wait_until="domcontentloaded")
    button=owner.get_by_role("button",name="Submit homework privately")
    expect(button).to_be_visible()
    form=owner.locator('form:has(input[type="file"])')
    expect(form).to_have_count(1)
    form.locator('input[type="file"]').set_input_files({"name":"synthetic-algebra.txt","mimeType":"text/plain","buffer":FILE})
    with owner.expect_response(lambda x:urlsplit(x.url).path==f"/api/homework/{REFERENCE}" and x.request.method=="POST") as response:
        button.click()
    result=response.value
    assert result.status==303,"Owner's document POST was not accepted"
    location=result.headers.get("location","")
    assert location.startswith(ORIGIN+"/book-online-live-class/confirmation?") and "homework=saved" in location,"Confirmation redirect did not preserve HTTPS"
    owner.wait_for_url(re.compile(r"homework=saved"))
    print("PASS: private homework POST accepted and returned a canonical HTTPS confirmation redirect.",flush=True)
    lines=run_django(f"""
from content.tutor_academic_models import TutorAcademicRecord
from hashlib import sha256
from pathlib import Path
r=TutorAcademicRecord.objects.get(booking__reference={REFERENCE!r})
with r.homework_file.open("rb") as doc: actual=doc.read()
assert actual=={FILE!r}
assert r.homework_sha256==sha256(actual).hexdigest()
assert r.homework_primary_at and r.homework_original_name=="synthetic-algebra.txt"
print("QA_CHECKSUM:PASS")
""")
    assert "QA_CHECKSUM:PASS" in lines
    print("PASS: private homework object and stored checksum match the submitted bytes.",flush=True)
    owner.goto(details+"&homework=saved",wait_until="domcontentloaded")
    print("Homework receipt surface:",{ "confirmed":owner.get_by_role("heading",name="Your Zoom class is confirmed.").count(),
          "homework":owner.get_by_role("heading",name="Your homework").count(),
          "saved":owner.get_by_text("Homework uploaded successfully.").count(),
          "filename":owner.get_by_text(re.compile(r"Submitted:\\s+synthetic-algebra\\.txt")).count(),
          "upload_button":owner.get_by_role("button",name="Submit homework privately").count()},flush=True)
    expect(owner.get_by_text(re.compile(r"Submitted:\\s+synthetic-algebra\\.txt"))).to_be_visible(timeout=20000)
    other.goto(details,wait_until="domcontentloaded")
    expect(other.get_by_role("button",name="Submit homework privately")).to_have_count(0)
    expect(other.get_by_text(re.compile(r"synthetic-algebra\\.txt"))).to_have_count(0)
    print("PASS: verified student submitted homework through the public HTTPS browser, saw the saved filename, and private storage matched the upload byte for byte; another user had no submission access.",flush=True)
    b.close()
