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


run_django("""
from django.contrib.auth import get_user_model
from django.utils import timezone
from datetime import timedelta
from content.models import TutorAvailabilitySlot
u=get_user_model().objects.create_user(username="qa-booking-offerer",first_name="Synthetic",last_name="Availability Tutor")
start=(timezone.now()+timedelta(days=2)).replace(second=0,microsecond=0)
TutorAvailabilitySlot.objects.create(tutor=u,programme="caps",subject="mathematics",level="Grade 12",
 starts_at=start,ends_at=start+timedelta(hours=2),zoom_join_url="https://zoom.example.test/j/1234567",is_active=True)
""")

with sync_playwright() as playwright:
    b=playwright.chromium.launch(env={k:os.environ[k] for k in ("PATH","HOME","LANG","LC_ALL","TZ","TMPDIR") if k in os.environ})
    one,two=signin(b,"OWNER"),signin(b,"TUTOR")
    warmed=subprocess.run(["docker","exec","student-e2e-front","node","-e",
        "(async()=>{const u='http://student-e2e-api:8000/api/v1/live-classes/slots/?programme=caps'; await fetch(u); const r=await fetch(u); if(r.status!==429) process.exit(1);})().catch(()=>process.exit(1))"],
        capture_output=True,timeout=15)
    assert warmed.returncode==0,"Guest allowance was not exhausted from the same frontend container's egress"
    print("PASS: the anonymous egress IP is rate-limited before both mobile timetable requests.",flush=True)
    for p in (one,two):
        p.goto(ORIGIN+SELECTION,wait_until="domcontentloaded")
        expect(p.get_by_text(TITLE,exact=True)).to_be_visible(timeout=25000)
        expect(p.get_by_role("link",name=re.compile("Choose this slot"))).to_be_visible()
        assert p.evaluate("document.documentElement.scrollWidth <= innerWidth"),"Mobile booking page overflows"
    print("PASS: two verified mobile students on the same blocked guest IP could read their timetable.",flush=True)
    one.get_by_role("link",name=re.compile("Choose this slot")).click()
    expect(one.get_by_role("heading",name="Confirm your tutor slot")).to_be_visible(timeout=25000)
    form=one.locator('form:has(input[name="m_payment_id"])')
    assert form.get_attribute("action")=="https://sandbox.payfast.co.za/eng/process"
    assert form.locator('input[name="amount"]').get_attribute("value")=="500.00"
    ref=form.locator('input[name="m_payment_id"]').get_attribute("value")
    assert re.fullmatch(r"[A-Za-z0-9_-]{1,120}",ref)
    one.reload(wait_until="domcontentloaded")
    expect(form.locator('input[name="m_payment_id"]')).to_have_value(ref)
    lines=run_django("""
from content.models import LiveClassBooking
import json
rows=list(LiveClassBooking.objects.values("reference","status","amount"))
print("QA "+json.dumps(rows,default=str))
""")
    peek=json.loads(next(k.removeprefix("QA ") for k in lines if k.startswith("QA ")))
    assert len(peek)==1 and peek[0]["reference"]==ref and peek[0]["amount"]=="500.00" and peek[0]["status"]=="pending_payment", "Expected a single pending checkout at the server price"
    two.reload(wait_until="domcontentloaded")
    expect(two.get_by_role("link",name=re.compile("Choose this slot"))).to_have_count(0)
    print("PASS: Sandbox checkout reviewed at R500 without contacting PayFast; refresh reused one pending booking and the competing student could not reserve it.",flush=True)
    b.close()
