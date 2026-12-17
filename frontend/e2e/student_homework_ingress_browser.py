"""Isolated real Chromium through a TLS-terminating proxy to Django homework."""
import hashlib, os, ssl, subprocess, sys
from datetime import timedelta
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
    tutor = get_user_model().objects.create_user(username="isolated-homework-tutor",first_name="Synthetic",last_name="Tutor")
    now=timezone.now()
    slot=TutorAvailabilitySlot.objects.create(tutor=tutor,programme="caps",subject="mathematics",level="Grade 10",
                                             starts_at=now-timedelta(days=5),ends_at=now-timedelta(days=5)+timedelta(hours=1),is_active=False)
    booking=LiveClassBooking.objects.create(reference=REFERENCE,idempotency_key="qa-audit-homework-private",student=student,slot=slot,programme="caps",subject="mathematics",
                                           level="Grade 10",topic="Synthetic homework",amount=0,status="completed",gateway_verified_at=now,confirmation_sent_at=now,reminder_sent_at=now)
    record=TutorAcademicRecord.objects.create(booking=booking,recorded_by=tutor,homework="assigned")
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
            with signed_context(browser,ORIGIN,390,844,who="other") as other:
                other_page=other.new_page()
                assert other_page.goto(ORIGIN+PATH).ok
                expect(other_page.get_by_role("heading",name="Your homework")).to_have_count(0)
            with signed_context(browser,ORIGIN,390,844) as owner:
                page=owner.new_page()
                assert page.goto(ORIGIN+PATH).ok
                expect(page.get_by_role("heading",name="Your homework")).to_be_visible()
                page.locator('input[name="file"]').set_input_files({"name":"synthetic-homework.txt","mimeType":"text/plain","buffer":BODY})
                with page.expect_response(lambda r:r.url==ORIGIN+POST and r.request.method=="POST") as uploaded:
                    page.get_by_role("button",name="Submit homework privately").click()
                rep=uploaded.value
                print("HOMEWORK HTTPS browser proxy HTTP",rep.status,flush=True)
                assert rep.status==303
                assert rep.headers["location"] == ORIGIN + PATH + "&homework=saved"
                expect(page.get_by_role("status").filter(has_text="Homework uploaded successfully.")).to_be_visible()
                expect(page.get_by_text("Submitted: synthetic-homework.txt")).to_be_visible()
                assert page.reload().ok
                expect(page.get_by_text("Submitted: synthetic-homework.txt")).to_be_visible()
            browser.close()
        record.refresh_from_db()
        assert record.homework_original_name=="synthetic-homework.txt" and record.homework_submitted_at
        assert record.homework_sha256==hashlib.sha256(BODY).hexdigest()
        assert record.homework_file.read()==BODY
        print("Chromium HTTPS upload, private booking ownership, persisted SHA-256 bytes and safe HTTPS redirect verified.")
    finally:
        for server in servers: server.shutdown()
if __name__=="__main__": main()
