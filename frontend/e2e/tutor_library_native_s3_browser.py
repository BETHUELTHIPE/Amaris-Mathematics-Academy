"""Real candidate browser, isolated tutor identity/database, native staging role on S3."""
import base64, hashlib, json, os, re, sys
from concurrent.futures import ThreadPoolExecutor
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread
from urllib.error import HTTPError
from urllib.parse import urlsplit, urlunsplit
from urllib.request import urlopen

from playwright.sync_api import expect, sync_playwright
from student_dashboard_speed import AUTH_PORT, CURRENT, FixtureServer, SESSIONS, signed_context

assert os.environ["DATABASE_URL"]=="postgres://ci:ci@127.0.0.1:5432/amaris_tutor_speed_e2e"
sys.path.insert(0,str(Path.cwd()/"backend"))
import django
django.setup()
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from content.models import TutorApplication
from content.library_models import LibraryResource

BODY=b"Amaris synthetic Tutor Library worksheet\n"
TITLE="Synthetic private Tutor Library AWS browser rehearsal"
owner=get_user_model().objects.create_user(username="native-library-fixture",email=SESSIONS["owner"]["user"]["email"],first_name="Synthetic Tutor")
owner.groups.add(Group.objects.create(name="Tutors"))
TutorApplication.objects.create(supabase_user_id=SESSIONS["owner"]["user"]["id"],email=owner.email,full_name="Synthetic Tutor",phone="+27820000001")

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
    with sync_playwright() as p, ThreadPoolExecutor(max_workers=1) as db:
        browser=p.chromium.launch(args=["--no-sandbox"])
        with signed_context(browser,CURRENT,390,844) as ctx:
            page=ctx.new_page()
            assert page.goto(CURRENT+"/tutor/dashboard/library").ok
            expect(page.get_by_role("heading",name="Library",exact=True)).to_be_visible()
            page.get_by_text("Upload a document for students").click()
            page.locator('[name="title"]').fill(TITLE)
            page.locator('[name="subject"]').fill("Mathematics")
            page.locator('select[name="curriculum"]').select_option("caps")
            page.locator('select[name="level"]').select_option("Grade 12")
            page.locator('[name="file"]').set_input_files({"name":"worksheet.txt","mimeType":"text/plain","buffer":BODY})
            page.locator('[name="sharing_permitted"]').check()
            with page.expect_response(lambda r:r.url.endswith("/api/library/upload") and r.request.method=="POST",timeout=50_000) as outcome:
                page.get_by_role("button",name="Upload to Library").click()
            response=outcome.value
            print("Native Tutor Library browser POST:",response.status,flush=True)
            if response.status==503:
                expect(page.get_by_role("alert").filter(has_text="Library file service")).to_be_visible()
                assert not db.submit(lambda: LibraryResource.objects.filter(title=TITLE).exists()).result()
                print("Verified: native browser shows a private-storage failure; no document row saved.",flush=True)
                raise SystemExit(4)
            assert response.ok,"Browser upload did not reach the expected storage code"
            expect(page.get_by_role("heading",name=TITLE)).to_be_visible()
            row=db.submit(lambda: LibraryResource.objects.get(title=TITLE)).result()
            assert row.uploaded_by_id==owner.pk and row.file.name=="tutor-library/v1/6e34e411a98d4a7eb151d83d9fa58c9c.txt"
            with page.expect_download(timeout=45_000) as download:
                page.get_by_role("link",name="Download "+TITLE).click()
            assert download.value.path().read_bytes()==BODY
            u=urlsplit(download.value.url)
            assert u.scheme=="https" and u.hostname.endswith(".amazonaws.com")
            try:
                with urlopen(urlunsplit((u.scheme,u.netloc,u.path,"","")),timeout=10):
                    raise AssertionError("Unsigned S3 access was unexpectedly allowed")
            except HTTPError as exc:
                assert exc.code in (401,403), "Unexpected unsigned S3 response"
            print("Real browser received exact fixture bytes through private S3; unsigned access denied.",flush=True)
finally:
    for s in servers:
        s.shutdown()
