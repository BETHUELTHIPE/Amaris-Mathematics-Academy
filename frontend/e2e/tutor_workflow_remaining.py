"""Actual isolated browser workflows; no real Zoom, payments, data, or mail."""
import os
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from decimal import Decimal
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from io import BytesIO
from pathlib import Path
from threading import Thread
import uuid

from playwright.sync_api import expect, sync_playwright
from pypdf import PdfReader
from student_dashboard_speed import AUTH_PORT, CURRENT, FixtureServer, SESSIONS, signed_context

assert os.environ["DATABASE_URL"] == "postgres://ci:ci@127.0.0.1:5432/amaris_tutor_remaining"
assert os.environ["EMAIL_BACKEND"] == "django.core.mail.backends.locmem.EmailBackend"
sys.path.insert(0, str(Path.cwd() / "backend"))
os.environ["DJANGO_SETTINGS_MODULE"] = "amaris_cms.settings"

import django
django.setup()
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.utils import timezone
from content.models import LiveClassBooking, StudentRecord, TutorAvailabilitySlot
from content.tutor_academic_models import TutorAcademicRecord
from content.tutor_finance_models import TutorContract, TutorEarning, TutorPayout
from content.tutor_personnel_models import TutorPersonnelRecord

TITLE = "Synthetic signed employment agreement for the isolated tutor workflow."
REF = "SYNTHETIC-EFT-CONFIRMED-01"
PENDING = "SYNTHETIC-EFT-PENDING-02"
ADMIN_PASSWORD = "isolated-synthetic-personnel-QA-only"
admin = get_user_model().objects.create_superuser(username="synthetic-admin", email="admin@example.test", password=ADMIN_PASSWORD)
group = Group.objects.create(name="Tutors")
users = {}
for who in ("owner", "other"):
    user = get_user_model().objects.create_user(username=f"fixture-{who}-tutor", email=SESSIONS[who]["user"]["email"])
    user.groups.add(group)
    users[who] = user
owner = users["owner"]
record = TutorPersonnelRecord.objects.create(tutor=owner, kind="contract", body=TITLE, issued_by=admin)

now = timezone.now()
for i, (label, status, verified) in enumerate([("Verified", "confirmed", True), ("Unverified", "confirmed", False)]):
    starts = now - timedelta(hours=6+i*3)
    slot = TutorAvailabilitySlot.objects.create(tutor=owner, programme="caps", subject="mathematics",
        level="Grade 12", starts_at=starts, ends_at=starts + timedelta(hours=1),
        zoom_join_url=f"https://zoom.example.test/j/{998000+i}")
    student = StudentRecord.objects.create(supabase_user_id=uuid.uuid4(),
        email=f"{label.lower()}-synthetic-student@example.test", first_name=label, last_name="Synthetic Student")
    LiveClassBooking.objects.create(reference=f"LCB-QA-{label.upper()}", idempotency_key=f"qa-class-{label}",
        student=student, slot=slot, programme=slot.programme, subject=slot.subject, level=slot.level,
        topic=f"{label} synthetic algebra", amount=Decimal("250.00"), status=status,
        gateway_verified_at=starts - timedelta(hours=1) if verified else None)

contract = TutorContract.objects.create(tutor=owner, service=TutorContract.Service.LIVE_CLASS,
    tutor_percent=Decimal("60.00"), effective_from=now-timedelta(days=30), contract_reference="QA CONTRACT")
for i, (ref, settled) in enumerate(((REF,True),(PENDING,False))):
    earning = TutorEarning.objects.create(tutor=owner, contract=contract,
        service=contract.service, source_reference=f"qa-payout-{i}", service_label="Synthetic lesson",
        gross=Decimal("250.00"), tutor_percent=Decimal("60.00"), tutor_amount=Decimal("150.00"),
        academy_amount=Decimal("100.00"), payment_verified_at=now,
        state=TutorEarning.State.PAID if settled else TutorEarning.State.READY)
    TutorPayout.objects.create(earning=earning, state=TutorPayout.State.PAID if settled else TutorPayout.State.PROCESSING,
        provider_name="Synthetic ledger only", provider_reference=ref, confirmed_at=now if settled else None)

class Proxy(BaseHTTPRequestHandler):
    def log_message(self,*_args):
        pass
    def proxy(self):
        body=self.rfile.read(int(self.headers.get("content-length","0"))) or None
        headers={k:v for k,v in self.headers.items() if k.lower() in {"authorization","accept","content-type"}}
        conn=HTTPConnection("127.0.0.1",8001,timeout=20)
        try:
            conn.request(self.command,self.path,body,headers=headers)
            r=conn.getresponse()
            payload=r.read()
            self.send_response(r.status)
            for k,v in r.getheaders():
                if k.lower() in {"content-type","location","content-disposition","cache-control","vary"}:
                    self.send_header(k,v)
            self.send_header("Content-Length",str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)
        except BrokenPipeError:
            pass
        finally:
            conn.close()
    do_GET=do_POST=do_PATCH=proxy

servers=[ThreadingHTTPServer(("127.0.0.1",AUTH_PORT),FixtureServer),ThreadingHTTPServer(("127.0.0.1",8000),Proxy)]
for s in servers:
    Thread(target=s.serve_forever,daemon=True).start()
try:
    with sync_playwright() as p, ThreadPoolExecutor(max_workers=1) as db:
        browser=p.chromium.launch(args=["--no-sandbox"])
        with signed_context(browser,CURRENT,390,844) as ctx:
            page=ctx.new_page()
            page.goto(CURRENT+"/tutor/dashboard")
            # Timetable booking cards belong to the signed-in approved tutor.
            good=page.get_by_role("article").filter(has_text="Booking LCB-QA-VERIFIED")
            bad=page.get_by_role("article").filter(has_text="Booking LCB-QA-UNVERIFIED")
            expect(good.get_by_text("verified-synthetic-student@example.test",exact=False)).to_be_visible()
            expect(bad.get_by_text("unverified-synthetic-student@example.test",exact=False)).to_have_count(0)
            expect(bad.locator('a[href="https://zoom.example.test/j/998001"]')).to_have_count(0)
            good.get_by_text("Record attendance, assessment and homework").click()
            good.locator('[name="attendance"]').select_option("attended")
            good.locator('[name="score"]').fill("0")
            good.locator('[name="homework"]').select_option("submitted")
            good.get_by_role("button",name="Save academic results").click()
            page.wait_for_url("**/*success=*",timeout=20_000)
            academic=db.submit(lambda:TutorAcademicRecord.objects.get(booking__reference="LCB-QA-VERIFIED")).result()
            assert academic.attendance=="attended" and academic.score==0 and academic.homework=="submitted"
            assert academic.zoom_joined_at is None
            print("Tutor records attendance, zero score and homework; Zoom evidence remains distinct.",flush=True)
            page.get_by_role("link",name="Earnings",exact=True).click()
            payments=page.get_by_role("region",name="Confirmed bank payments")
            expect(payments.get_by_text(REF)).to_be_visible()
            expect(payments.get_by_text(PENDING)).to_have_count(0)
            print("Private earnings shows settled transfer only; no bank or payout operation called.",flush=True)

            page.goto(CURRENT+"/tutor/dashboard/personnel")
            offered=page.get_by_role("article").filter(has_text=TITLE)
            expect(offered.get_by_role("heading",name="contract — offered")).to_be_visible()
            submit=offered.get_by_role("button",name="Submit confirmed form")
            submit.click()
            assert offered.locator('[name="signed_name"]').evaluate("(input) => input.validity.valueMissing")
            assert db.submit(lambda:TutorPersonnelRecord.objects.get(pk=record.pk).submitted_at).result() is None
            offered.locator('[name="signed_name"]').fill("Synthetic Tutor")
            offered.locator('[name="consent"]').check()
            submit.click()
            expect(page.get_by_text("Form saved.",exact=False)).to_be_visible(timeout=20_000)
            accepted=page.get_by_role("article").filter(has_text=TITLE)
            with page.expect_download() as downloaded:
                accepted.get_by_role("link",name="Download your PDF").click()
            signed=downloaded.value.path().read_bytes()
            stored=db.submit(lambda:bytes(TutorPersonnelRecord.objects.get(pk=record.pk).pdf)).result()
            assert signed == stored
            pdf=PdfReader(BytesIO(signed))
            assert any("Synthetic Tutor" in (x.extract_text() or "") for x in pdf.pages)
            assert pdf.pages[0].images
            print("Tutor unsigned submission blocked; signed letterhead PDF downloaded byte for byte.",flush=True)
        with signed_context(browser,CURRENT,1440,900,who="other") as ctx:
            page=ctx.new_page()
            page.goto(CURRENT+"/tutor/dashboard?section=earnings")
            expect(page.get_by_text("No confirmed bank payments yet.")).to_be_visible()
            assert REF not in page.content() and "LCB-QA-VERIFIED" not in page.content()
            assert ctx.request.get(CURRENT+f"/api/tutor-personnel/{record.pk}").status==404
        with signed_context(browser,CURRENT,390,844,signed=False) as ctx:
            page=ctx.new_page()
            page.goto(CURRENT+"/tutor/dashboard")
            page.wait_for_url("**/tutor/login")
            assert ctx.request.get(CURRENT+f"/api/tutor-personnel/{record.pk}").status in (401,403)
        from django.conf import settings
        from django.test import Client

        def admin_session():
            # Issue a real session through Django's configured authentication backend
            # on the disposable DB, rather than relying on Jazzmin login presentation.
            client = Client()
            assert client.login(username="synthetic-admin", password=ADMIN_PASSWORD)
            return client.cookies[settings.SESSION_COOKIE_NAME].value

        with browser.new_context(accept_downloads=True) as ctx:
            ctx.add_cookies([{
                "name": settings.SESSION_COOKIE_NAME,
                "value": db.submit(admin_session).result(),
                "domain": "127.0.0.1",
                "path": "/",
                "httpOnly": True,
                "sameSite": "Lax",
            }])
            page=ctx.new_page()
            response = page.goto(f"http://127.0.0.1:8001/admin/content/tutorpersonnelrecord/{record.pk}/change/")
            assert response.ok and page.url.endswith("/change/")
            with page.expect_download() as admin_pdf:
                page.get_by_role("link",name="Download PDF",exact=True).click()
            assert admin_pdf.value.path().read_bytes()==signed
            print("Signed Django administrator downloaded same signed PDF; other tutor and anonymous denied.",flush=True)
finally:
    for s in servers:
        s.shutdown()
