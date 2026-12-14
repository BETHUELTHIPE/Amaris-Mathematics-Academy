"""Student Chrome -> dashboard -> Django -> genuine private S3, plus the official DBE archive."""

import hashlib
import http.client
import os
import re
import threading
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import urlopen
from wsgiref.simple_server import WSGIRequestHandler, make_server
from http.server import ThreadingHTTPServer

import boto3
import django
from django.conf import settings
from django.core.wsgi import get_wsgi_application
from playwright.sync_api import expect, sync_playwright
from storages.backends.s3 import S3Storage

from student_dashboard_speed import API_PORT, AUTH_PORT, CURRENT, FixtureServer, layout_fits, signed_context

REGION = "eu-north-1"
ACCOUNT = "110156539003"
BUCKET = f"amaris-mathematics-academy-media-stage-{ACCOUNT}-{REGION}"
KEY = "curriculum/reviewed-siyavula/v1/caps/grade-12/mathematics/af/caps-mathematics-12-af-learner-pdf-93afc37dc0ef15c9.pdf"
DIGEST = "93afc37dc0ef15c9c1b673f951463489a88e4a8d2328e850ef94ab6e4e2eb10d"
FILENAME = "siyavula-grade-12-mathematics-afrikaans.pdf"
TITLE = "Siyavula Grade 12 Mathematics (Afrikaans)"
BOOK_ID = "4e131895-d6ed-4e23-923e-64358029ca36"
DJANGO_PORT = 8911
DBE = "https://www.education.gov.za/Examinations/NSCPastExaminationpapers/tabid/593/Default.aspx"


class QuietHandler(WSGIRequestHandler):
    def log_message(self, *_args):
        pass


class FullstackFixture(FixtureServer):
    def do_GET(self):
        path = urlsplit(self.path).path.removeprefix("/api/v1")
        if not path.startswith("/student/library/"):
            return super().do_GET()
        target = "/api/v1" + path + ("?" + urlsplit(self.path).query if urlsplit(self.path).query else "")
        # Deliberately do not follow the Django redirect; the browser must download directly from S3.
        conn = http.client.HTTPConnection("127.0.0.1", DJANGO_PORT, timeout=10)
        try:
            auth = self.headers.get("Authorization")
            conn.request("GET", target, headers={"Host": "localhost", **({"Authorization": auth} if auth else {})})
            reply = conn.getresponse()
            body = reply.read()
            self.send_response(reply.status)
            for key in ("Location", "Content-Type", "Cache-Control", "Content-Disposition", "X-Content-Type-Options"):
                if reply.getheader(key):
                    self.send_header(key, reply.getheader(key))
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        finally:
            conn.close()


def start_stack():
    assert os.environ["AWS_REGION"] == REGION
    assert boto3.client("sts", region_name=REGION).get_caller_identity()["Account"] == ACCOUNT
    django.setup()
    assert settings.DATABASES["default"]["ENGINE"] == "django.db.backends.sqlite3"
    assert settings.DATABASES["default"]["NAME"] == "/tmp/amaris-student-exam-browser.sqlite3"
    from content.library_models import LibraryResource

    client = boto3.client("s3", region_name=REGION)
    head = client.head_object(Bucket=BUCKET, Key=KEY, ExpectedBucketOwner=ACCOUNT, ChecksumMode="ENABLED")
    import base64

    assert base64.b64decode(head["ChecksumSHA256"]).hex() == DIGEST and head["ContentLength"] == 4952883
    LibraryResource._meta.get_field("file").storage = S3Storage(
        bucket_name=BUCKET, region_name=REGION, signature_version="s3v4", default_acl=None,
        querystring_auth=True, querystring_expire=300, addressing_style="virtual",
    )
    LibraryResource.objects.create(
        id=BOOK_ID, title=TITLE, description="Existing licensed S3 edition; isolated publication fixture.",
        resource_type="textbook", subject="Mathematics", level="Grade 12",
        file=KEY, original_name=FILENAME, size_bytes=head["ContentLength"],
        content_type="application/pdf", is_published=True, sharing_permitted=True,
    )
    service = make_server("127.0.0.1", DJANGO_PORT, get_wsgi_application(), handler_class=QuietHandler)
    threading.Thread(target=service.serve_forever, daemon=True).start()
    for port in (AUTH_PORT, API_PORT):
        fixture = ThreadingHTTPServer(("127.0.0.1", port), FullstackFixture)
        threading.Thread(target=fixture.serve_forever, daemon=True).start()


def official_pdf(href):
    assert urlsplit(href).hostname == "www.education.gov.za"
    with urlopen(href, timeout=40) as response:
        assert response.status == 200 and urlsplit(response.url).hostname == "www.education.gov.za"
        assert response.read(5) == b"%PDF-"


def main():
    start_stack()
    with sync_playwright() as playwright, TemporaryDirectory(prefix="amaris-student-pdf-qa-") as temp:
        browser = playwright.chromium.launch(args=["--no-sandbox"])
        allowed = re.compile(r"^https://(?:www\.education\.gov\.za|" + re.escape(BUCKET) +
                             r"\.s3(?:\.eu-north-1)?\.amazonaws\.com)/")
        for width, height in [(390, 844), (1440, 1000)]:
            ctx = signed_context(browser, CURRENT, width, height)
            ctx.route(allowed, lambda route: route.continue_())
            page = ctx.new_page()
            page.goto(CURRENT + "/dashboard")
            nav = page.get_by_role("navigation", name="Dashboard navigation")
            nav.get_by_role("link", name="Library", exact=True).click()
            page.wait_for_url("**/dashboard/library")
            card = page.get_by_role("article").filter(has=page.get_by_role("heading", name=TITLE, exact=True))
            expect(card).to_have_count(1)
            layout_fits(page)
            download_control = card.get_by_role("link", name=re.compile(r"^Download"))
            with page.expect_download(timeout=45000) as captured:
                download_control.click()
            download = captured.value
            assert download.suggested_filename == FILENAME
            assert urlsplit(download.url).hostname in {f"{BUCKET}.s3.{REGION}.amazonaws.com", f"{BUCKET}.s3.amazonaws.com"}
            local = Path(temp) / f"{width}.pdf"
            download.save_as(local)
            with local.open("rb") as file:
                assert hashlib.file_digest(file, "sha256").hexdigest() == DIGEST
            print(f"STUDENT_TEXTBOOK_DOWNLOAD_PASSED {width}px S3 exact SHA-256", flush=True)

            nav.get_by_role("link", name="Past papers & memos", exact=True).click()
            page.wait_for_url("**/dashboard/exam-papers")
            expect(page.get_by_role("heading", name="Past papers & memos", exact=True)).to_be_visible()
            layout_fits(page)
            link = page.get_by_role("link", name=re.compile(r"^Browse exam papers and memos"))
            assert link.get_attribute("href") == DBE
            assert link.get_attribute("target") == "_blank"
            if width == 390:
                with page.expect_popup(timeout=45000) as new_tab:
                    link.click()
                popup = new_tab.value
                popup.wait_for_url(re.compile(r"^https://www\.education\.gov\.za/"), timeout=45000)
                assert urlsplit(popup.url).hostname == "www.education.gov.za"
                with urlopen(DBE, timeout=35) as response:
                    assert response.status == 200 and response.headers.get_content_type() == "text/html"
                official_pdf(page.get_by_role("link", name=re.compile(r"^Open question paper")).first.get_attribute("href"))
                official_pdf(page.get_by_role("link", name=re.compile(r"^Open memorandum")).first.get_attribute("href"))
            print(f"STUDENT_EXAM_ARCHIVE_LINK_PASSED {width}px official DBE", flush=True)
            ctx.close()
        ctx = signed_context(browser, CURRENT, 390, 844, signed=False)
        response = ctx.request.get(CURRENT + f"/api/library/{BOOK_ID}/download?role=student", max_redirects=0)
        assert response.status == 401
        page = ctx.new_page()
        page.goto(CURRENT + "/dashboard/exam-papers")
        page.wait_for_url("**/login?next=**")
        expect(page.get_by_role("heading", name="Official exam archives")).to_have_count(0)
        print("SIGNED_OUT_STUDENT_ROUTES_DENIED", flush=True)
        ctx.close()
        browser.close()
    try:
        with urlopen(f"https://{BUCKET}.s3.{REGION}.amazonaws.com/{KEY}", timeout=15):
            raise AssertionError("Unsigned S3 unexpectedly succeeded")
    except HTTPError as error:
        assert error.code == 403


if __name__ == "__main__":
    main()
