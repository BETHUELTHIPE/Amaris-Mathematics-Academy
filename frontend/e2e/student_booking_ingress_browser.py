"""Isolated real Chromium to the server-signed PayFast sandbox review; no payment."""
import hashlib, os, ssl, subprocess, sys
from datetime import timedelta
from decimal import Decimal
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread

from playwright.sync_api import expect, sync_playwright
from student_dashboard_speed import AUTH_PORT, FixtureServer, SESSIONS, signed_context

assert os.environ["DATABASE_URL"] == "postgres://ci:ci@127.0.0.1:5432/amaris_student_homework_e2e"
sys.path.insert(0, str(Path.cwd() / "backend"))
import django
django.setup()
from django.contrib.auth import get_user_model
from django.utils import timezone
from content.models import LiveClassBooking, StudentRecord, TutorAvailabilitySlot
from content.tutor_academic_models import TutorAcademicRecord

ORIGIN = "https://127.0.0.1:3443"
BODY = b"Student homework isolated fixture\n"
REFERENCE = "QA-AUDIT-HOMEWORK-ISOLATED"
PATH = "/book-online-live-class/confirmation?reference=" + REFERENCE
POST = "/api/homework/" + REFERENCE

class DjangoProxy(BaseHTTPRequestHandler):
    def log_message(self, *args): pass
    def proxy(self):
        body = self.rfile.read(int(self.headers.get("Content-Length","0"))) or None
        headers = {k:v for k,v in self.headers.items() if k.lower() in {"authorization","accept","content-type"}}
        conn = HTTPConnection("127.0.0.1", 8001, timeout=12)
        try:
            conn.request(self.command, self.path, body, headers=headers)
            rep=conn.getresponse()
            payload=rep.read()
            self.send_response(rep.status)
            for k,v in rep.getheaders():
                if k.lower() in {"content-type","content-disposition","cache-control","vary"}:
                    self.send_header(k,v)
            self.send_header("Content-Length",str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)
        finally:
            conn.close()
    do_GET=do_POST=proxy

class TLSProxy(BaseHTTPRequestHandler):
    def log_message(self, *args): pass
    def proxy(self):
        body = self.rfile.read(int(self.headers.get("Content-Length","0"))) or None
        headers = {k:v for k,v in self.headers.items() if k.lower() not in {"connection","x-forwarded-proto","x-forwarded-host","x-forwarded-port","accept-encoding"}}
        headers.update({"X-Forwarded-Proto":"https","X-Forwarded-Host":self.headers["Host"],"X-Forwarded-Port":"3443"})
        conn=HTTPConnection("127.0.0.1",3000,timeout=25)
        try:
            conn.request(self.command,self.path,body,headers=headers)
            r=conn.getresponse()
            payload=r.read()
            self.send_response(r.status)
            for k,v in r.getheaders():
                if k.lower() not in {"content-length","transfer-encoding","connection"}:
                    self.send_header(k,v)
            self.send_header("Content-Length",str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)
        except BrokenPipeError:
            pass
        finally:
            conn.close()
    do_GET=do_POST=proxy

def main():
    session = SESSIONS["owner"]["user"]
    student = StudentRecord.objects.create(supabase_user_id=session["id"],email=session["email"],first_name="Riley",last_name="Fixture")
    tutor = get_user_model().objects.create_user(username="isolated-booking-tutor",first_name="Synthetic",last_name="Tutor")
    starts=timezone.now()+timedelta(days=5)
    slot=TutorAvailabilitySlot.objects.create(tutor=tutor,programme="caps",subject="mathematics",level="Grade 10",
                                             starts_at=starts,ends_at=starts+timedelta(hours=1),is_active=True,
                                             zoom_join_url="https://zoom.example.test/j/123456789")
    TutorAvailabilitySlot.objects.create(tutor=tutor,programme="caps",subject="mathematics",level="Grade 10",
                                          starts_at=starts+timedelta(hours=2),ends_at=starts+timedelta(hours=3),is_active=True)
    topic="Synthetic isolated student booking"
    tls=ThreadingHTTPServer(("127.0.0.1",3443),TLSProxy)
    cert=Path(os.environ["RUNNER_TEMP"],"homework-local.crt")
    key=Path(os.environ["RUNNER_TEMP"],"homework-local.key")
    context=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(cert,key)
    tls.socket=context.wrap_socket(tls.socket,server_side=True)
    servers=[tls,ThreadingHTTPServer(("127.0.0.1",AUTH_PORT),FixtureServer),ThreadingHTTPServer(("127.0.0.1",8000),DjangoProxy)]
    for server in servers: Thread(target=server.serve_forever,daemon=True).start()
    try:
        args=["--no-sandbox","--ignore-certificate-errors-spki-list="+os.environ["HOMEWORK_QA_CERT_SPKI"]]
        with sync_playwright() as driver:
            browser=driver.chromium.launch(args=args)
            with signed_context(browser,ORIGIN,390,844) as owner:
                page=owner.new_page()
                assert page.goto(ORIGIN+"/book-online-live-class").ok
                page.locator('select[name="programme"]').select_option("caps")
                page.locator('select[name="subject"]').select_option("mathematics")
                page.locator('select[name="level"]').select_option("Grade 10")
                page.locator('select[name="topic"]').select_option(label="Another chapter / assignment / exam question")
                page.locator('input[name="customTopic"]').fill(topic)
                page.get_by_role("button",name="Show available tutor times").click()
                slots=page.get_by_role("link",name="Choose this slot")
                expect(slots).to_have_count(1)
                assert f"slot={slot.pk}&" in slots.get_attribute("href")
                slots.click()
                expect(page.get_by_role("heading",name="Confirm your tutor slot")).to_be_visible()
                pay=page.get_by_role("button",name="Pay R250.00 with PayFast")
                expect(pay).to_be_visible()
                payform=page.locator('form[action^="https://sandbox.payfast.co.za/"]')
                expect(payform).to_have_count(1)
                assert payform.locator('input[name="amount"]').get_attribute("value")=="250.00"
                assert payform.locator('input[name="signature"]').get_attribute("value")
                assert payform.locator('input[name="m_payment_id"]').get_attribute("value")
                assert "zoom.example.test" not in page.content()
            browser.close()
        booking=LiveClassBooking.objects.get(student=student,slot=slot,topic=topic)
        assert booking.amount==Decimal("250.00") and not booking.gateway_verified_at and not booking.paid_at
        assert not booking.invoice_number and not booking.confirmation_sent_at
        print("Real Chromium reserved the chosen tutor slot and verified server-signed R250.00 PayFast sandbox review. No payment, invoice, email or Zoom meeting issued.",flush=True)
    finally:
        for server in servers: server.shutdown()
if __name__=="__main__": main()
