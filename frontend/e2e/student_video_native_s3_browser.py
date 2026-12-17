"""Real candidate browser, isolated student identity/database, native staging role on S3."""
import base64, hashlib, hmac, json, os, re, sys
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread
from urllib.error import HTTPError
from urllib.parse import urlsplit, urlunsplit
from urllib.request import urlopen

from playwright.sync_api import expect, sync_playwright
from student_dashboard_speed import AUTH_PORT, CURRENT, FixtureServer, SESSIONS, signed_context, b64

assert os.environ["DATABASE_URL"]=="postgres://ci:ci@127.0.0.1:5432/amaris_student_video_e2e"
sys.path.insert(0,str(Path.cwd()/"backend"))
import django
django.setup()
from content.models import VideoRequest, VideoRequestDocument


BODY=b"%PDF-1.4\nSynthetic Amaris student video attachment\n%%EOF\n"
UID="00000000-0000-4000-8000-000000009316"
TOPIC="Synthetic student requested-video storage QA"
session=SESSIONS["owner"]
session["user"]["id"]=UID
session["user"]["user_metadata"].update(curriculum="caps",academic_level="Grade 12")
header,claims,_=session["access_token"].split(".")
old=json.loads(base64.urlsafe_b64decode(claims+"="*(-len(claims)%4)))
old.update(sub=UID,user_metadata=session["user"]["user_metadata"])
signing=header+"."+b64(json.dumps(old).encode())
session["access_token"]=signing+"."+b64(hmac.new(b"dashboard-local-fixture-only",signing.encode(),hashlib.sha256).digest())
class Proxy(BaseHTTPRequestHandler):
    def log_message(self,*_args):
        pass
    def proxy(self):
        body=self.rfile.read(int(self.headers.get("content-length","0"))) or None
        headers={k:v for k,v in self.headers.items() if k.lower() in {"authorization","accept","content-type"}}
        conn=HTTPConnection("127.0.0.1",8001,timeout=38)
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
    with sync_playwright() as p:
        browser=p.chromium.launch(args=["--no-sandbox"])
        with signed_context(browser,CURRENT,390,844) as ctx:
            ctx.route(re.compile(r"https?://(?!127\.0\.0\.1(?::|/))"), lambda r:r.abort())
            page=ctx.new_page()
            assert page.goto(CURRENT+"/request-a-video").ok
            expect(page.get_by_text("Supporting documents (optional)")).to_be_visible()
            page.locator('select[name="programme"]').select_option("caps")
            page.locator('select[name="subject"]').select_option("mathematics")
            page.locator('select[name="level"]').select_option("Grade 12")
            page.locator('select[name="topic"]').select_option(label="Another chapter / assignment / exam question")
            page.locator('input[name="customTopic"]').fill(TOPIC)
            page.locator('select[name="request_type"]').select_option("chapter_topic")
            page.locator('input[name="documents"]').set_input_files({"name":"fixture.pdf","mimeType":"application/pdf","buffer":BODY})
            with page.expect_response(lambda r:r.url.endswith("/api/video-requests/checkout") and r.request.method=="POST",timeout=50_000) as outcome:
                page.get_by_role("button",name="Review secure payment").click()
            response=outcome.value
            print("Native student browser checkout POST:",response.status,flush=True)
            assert response.status==201,"Attachment checkout did not confirm"
            expect(page.get_by_role("heading",name="Confirm your requested video")).to_be_visible()
            ref=response.json()["request_reference"]
            response_body=response.text()
finally:
            conn.close()
    do_GET=do_POST=do_PATCH=proxy

servers=[ThreadingHTTPServer(("127.0.0.1",AUTH_PORT),FixtureServer),ThreadingHTTPServer(("127.0.0.1",8000),Proxy)]
for s in servers:
    Thread(target=s.serve_forever,daemon=True).start()

try:
    with sync_playwright() as p:
        browser=p.chromium.launch(args=["--no-sandbox"])
        with signed_context(browser,CURRENT,390,844) as ctx:
            ctx.route(re.compile(r"https?://(?!127\.0\.0\.1(?::|/))"), lambda r:r.abort())
            page=ctx.new_page()
            assert page.goto(CURRENT+"/request-a-video").ok
            expect(page.get_by_text("Supporting documents (optional)")).to_be_visible()
            page.locator('select[name="programme"]').select_option("caps")
            page.locator('select[name="subject"]').select_option("mathematics")
            page.locator('select[name="level"]').select_option("Grade 12")
            page.locator('select[name="topic"]').select_option(label="Another chapter / assignment / exam question")
            page.locator('input[name="customTopic"]').fill(TOPIC)
            page.locator('select[name="request_type"]').select_option("chapter_topic")
            page.locator('input[name="documents"]').set_input_files({"name":"fixture.pdf","mimeType":"application/pdf","buffer":BODY})
            with page.expect_response(lambda r:r.url.endswith("/api/video-requests/checkout") and r.request.method=="POST",timeout=50_000) as outcome:
                page.get_by_role("button",name="Review secure payment").click()
            response=outcome.value
            print("Native student browser checkout POST:",response.status,flush=True)
            assert response.status==201,"Attachment checkout did not confirm"
            expect(page.get_by_role("heading",name="Confirm your requested video")).to_be_visible()
            ref=response.json()["request_reference"]
            row=VideoRequest.objects.get(reference=ref)
            assert str(row.student.supabase_user_id)==UID and row.topic==TOPIC and row.status==VideoRequest.Status.PENDING_PAYMENT
            document=VideoRequestDocument.objects.get(request=row)
            assert document.original_name=="fixture.pdf" and document.size_bytes==len(BODY)
            assert document.sha256==hashlib.sha256(BODY).hexdigest()
            assert document.storage_path.startswith("video-request-documents/"+UID+"/")
            manifest=Path(os.environ["RUNNER_TEMP"],"student-video-synthetic.json")
            info=json.loads(manifest.read_text())
            assert info["key"]==document.storage_path and info["version"] and info["sha"]==document.sha256
            assert info["unsigned_denied"]
            assert document.storage_path not in response.text()
            print("Browser → authenticated checkout → native ECS S3 → exact bytes; unsigned AWS read denied, no payment submitted.",flush=True)
finally:
    for s in servers:
        s.shutdown()
