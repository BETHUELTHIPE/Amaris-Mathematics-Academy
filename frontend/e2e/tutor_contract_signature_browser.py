"""Browser + database + worker + SMTP acceptance for synthetic tutor contracts."""
from concurrent.futures import ThreadPoolExecutor
from email import policy
from email.parser import BytesParser
from hashlib import sha256
from http.server import ThreadingHTTPServer
from io import BytesIO
from json import dumps, load
import os
from pathlib import Path
from threading import Thread
import time
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import django
from playwright.sync_api import expect, sync_playwright
from pypdf import PdfReader

from student_dashboard_speed import AUTH_PORT, CURRENT, FixtureServer, SESSIONS, signed_context

DJANGO = "http://127.0.0.1:8000"
MAILPIT = "http://127.0.0.1:8025"
ADMIN = "contract-qa-admin@example.test"
ADMIN_PATH = "/admin/content/tutorpersonnelrecord/"
TEXT = "QA ONLY. Synthetic employment agreement for isolated browser acceptance. It has no legal effect."
SIGNER = "QA Tutor Contract Fixture"
PASSWORD = "QA-contract-browser-only-2026!"
ROOT = Path(os.environ["CONTRACT_QA_STORE"])


def wait_for(fn, what, seconds=30):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if result := fn():
            return result
        time.sleep(0.4)
    raise AssertionError(what)


def load_json(url):
    with urlopen(url, timeout=6) as response:
        return load(response)


def accept_status(id_, payload, actor):
    req = Request(DJANGO + f"/api/v1/tutor/personnel/{id_}/accept/", headers={
        "Authorization": "Bearer " + SESSIONS[actor]["access_token"],
        "Content-Type": "application/json",
    }, data=dumps(payload).encode(), method="POST")
    try:
        with urlopen(req, timeout=10) as response:
            return response.status
    except HTTPError as err:
        return err.code


def admin_log_in(page, username):
    page.goto(DJANGO + "/admin/login/?next=/admin/")
    page.locator('[name="username"]').fill(username)
    page.locator('[name="password"]').fill(PASSWORD)
    page.locator('form :is(input, button)[type="submit"]').click()
    page.wait_for_url("**/admin/")


def main():
    django.setup()
    from django.contrib.auth import get_user_model
    from django.contrib.auth.models import Group
    from django.utils import timezone
    from content.tutor_personnel_models import TutorPersonnelRecord as Record

    model = get_user_model()
    model.objects.create_superuser(username="contract-qa-admin", email=ADMIN, password=PASSWORD)
    model.objects.create_user(username="contract-qa-staff", email="staff@example.test", password=PASSWORD, is_staff=True)
    owner = model.objects.create_user(username="contract-qa-owner", email="owner@example.test", first_name="Contract", last_name="Owner")
    other = model.objects.create_user(username="contract-qa-other", email="other@example.test", first_name="Other", last_name="Tutor")
    group = Group.objects.create(name="Tutors")
    owner.groups.add(group)
    other.groups.add(group)
    ROOT.mkdir(parents=True, exist_ok=True)
    blocked_secondary = ROOT / "secondary"
    blocked_secondary.write_text("QA: forces the secondary storage adapter to fail safely")
    auth = ThreadingHTTPServer(("127.0.0.1", AUTH_PORT), FixtureServer)
    Thread(target=auth.serve_forever, daemon=True).start()
    try:
        with sync_playwright() as pw, ThreadPoolExecutor(max_workers=1) as pool:
            browser = pw.chromium.launch(executable_path=os.getenv("CHROME") or None, args=["--no-sandbox"])
            db = lambda f: pool.submit(f).result()
            with browser.new_context() as staff:
                page = staff.new_page()
                admin_log_in(page, "contract-qa-staff")
                denied = page.goto(DJANGO + ADMIN_PATH + "add/")
                assert denied and denied.status == 403
            with browser.new_context() as admin:
                page = admin.new_page()
                admin_log_in(page, "contract-qa-admin")
                page.goto(DJANGO + ADMIN_PATH + "add/")
                page.locator('[name="tutor"]').select_option(str(owner.pk))
                page.locator('[name="body"]').fill(TEXT)
                page.locator('[name="_save"]').click()
                page.wait_for_url("**/tutorpersonnelrecord/")
                row = db(lambda: Record.objects.get(tutor_id=owner.pk))
                assert row.status == "offered" and row.issued_by_id and row.pdf is None
                print("PASS Superuser issued the contract in Django Admin; ordinary staff denied.", flush=True)
                assert load_json(MAILPIT + "/api/v1/messages")["total"] == 0

                with signed_context(browser, CURRENT, 320, 720, who="other") as other_ctx:
                    other_page = other_ctx.new_page()
                    other_page.goto(CURRENT + "/tutor/dashboard/personnel")
                    expect(other_page.get_by_role("heading", name="Your agreements and submitted forms")).to_be_visible()
                    assert TEXT not in other_page.content()
                    assert other_ctx.request.get(CURRENT + f"/api/tutor-personnel/{row.id}").status == 404
                assert accept_status(row.id, {"signed_name": SIGNER, "consent": True, "version": "0"*64}, "other") == 404
                assert accept_status(row.id, {"signed_name": SIGNER, "consent": True, "version": "0"*64}, "owner") == 409
                assert accept_status(row.id, {"signed_name": SIGNER, "consent": False, "version": sha256(TEXT.encode()).hexdigest()}, "owner") == 400
                print("PASS Wrong tutor, stale contract version and absent consent denied.", flush=True)

                with signed_context(browser, CURRENT, 320, 720) as owner_ctx:
                    tutor = owner_ctx.new_page()
                    tutor.goto(CURRENT + "/tutor/dashboard/personnel")
                    box = tutor.locator("article").filter(has_text=TEXT)
                    expect(box.get_by_role("heading", name="contract — offered")).to_be_visible()
                    signature = box.get_by_role("textbox", name="Typed signature", exact=False)
                    signature.focus()
                    tutor.keyboard.press("Tab")
                    expect(box.get_by_role("status").filter(has_text="Type your full name as your signature.")).to_be_visible()
                    expect(signature).to_have_attribute("aria-invalid", "true")
                    observed_posts = []
                    tutor.on("request", lambda req: observed_posts.append(req.method) if req.method == "POST" else None)
                    box.get_by_role("button", name="Submit confirmed form").click()
                    alert = box.get_by_role("alert")
                    expect(alert).to_contain_text("Type your full name as your signature.")
                    expect(alert).to_contain_text("Tick the box")
                    expect(signature).to_be_focused()
                    signature.fill("   ")
                    box.locator('[name="consent"]').check()
                    box.get_by_role("button", name="Submit confirmed form").click()
                    expect(alert).to_contain_text("Type your full name as your signature.")
                    assert not observed_posts
                    assert db(lambda: Record.objects.get(pk=row.pk).submitted_at) is None
                    signature.fill(SIGNER)
                    expect(alert).to_have_count(0)
                    expect(signature).to_have_attribute("aria-invalid", "false")
                    box.get_by_role("button", name="Submit confirmed form").click()
                    expect(tutor.get_by_text("Form saved.", exact=False)).to_be_visible()
                    expect(box.get_by_role("heading", name="contract — accepted")).to_be_visible()
                    with tutor.expect_download() as download:
                        box.get_by_role("link", name="Download your PDF").click()
                    pdf = download.value.path().read_bytes()
                    accepted = db(lambda: Record.objects.get(pk=row.pk))
                    assert bytes(accepted.pdf) == pdf and sha256(pdf).hexdigest() == accepted.sha256
                    for leaf in PdfReader(BytesIO(pdf)).pages:
                        assert leaf.images and "Amaris" in leaf.extract_text()
                    assert SIGNER in PdfReader(BytesIO(pdf)).pages[0].extract_text()
                    replay = {"signed_name": SIGNER, "consent": True, "version": sha256(TEXT.encode()).hexdigest()}
                    assert accept_status(row.pk, replay, "owner") == 200
                    assert db(lambda: (Record.objects.count(), Record.objects.get(pk=row.pk).sha256)) == (1, accepted.sha256)
                    print("PASS Tutor accepted at 320px; private signed letterhead PDF matched the immutable record; replay did not change it.", flush=True)

                with signed_context(browser, CURRENT, 320, 720, who="other") as other_ctx:
                    assert other_ctx.request.get(CURRENT + f"/api/tutor-personnel/{row.id}").status == 404
                anon = browser.new_context()
                assert anon.request.get(CURRENT + f"/api/tutor-personnel/{row.id}").status in (401,403,404)
                anon.close()

                failed = wait_for(lambda: db(lambda: Record.objects.filter(pk=row.pk, attempts__gt=0, primary_at__isnull=False,
                                                                           backup_at__isnull=True, emailed_at__isnull=True).exists()),
                                  "Worker did not record the deliberate secondary-store failure")
                assert failed and load_json(MAILPIT + "/api/v1/messages")["total"] == 0
                blocked_secondary.unlink()
                blocked_secondary.mkdir()
                db(lambda: Record.objects.filter(pk=row.pk).update(retry_at=timezone.now()))
                wait_for(lambda: db(lambda: Record.objects.filter(pk=row.pk, backup_at__isnull=False, emailed_at__isnull=False).exists()),
                         "Worker did not finish the archive and email after recovery")
                messages = load_json(MAILPIT + "/api/v1/messages")
                assert messages["total"] == 1
                msg_id = messages["messages"][0]["ID"]
                with urlopen(MAILPIT + "/api/v1/message/" + msg_id + "/raw", timeout=6) as stream:
                    msg = BytesParser(policy=policy.default).parse(stream)
                assert [address.addr_spec for address in msg["To"].addresses] == [ADMIN]
                html = msg.get_body(preferencelist=("html",)).get_content()
                assert "Amaris" in html and str(accepted) in html
                attached = [part.get_payload(decode=True) for part in msg.iter_attachments()
                            if part.get_content_type() == "application/pdf"]
                assert attached == [pdf]
                assert all((ROOT / dest / accepted.document_key).read_bytes() == pdf for dest in ("primary","secondary"))
                time.sleep(6)
                assert load_json(MAILPIT + "/api/v1/messages")["total"] == 1
                print("PASS Beat → Valkey → Celery retried the failed backup; both archive copies and one branded admin email matched the PDF exactly.", flush=True)

                with signed_context(browser, CURRENT, 390, 844) as owner_ctx:
                    tutor = owner_ctx.new_page()
                    tutor.goto(CURRENT + "/tutor/dashboard/personnel")
                    for title, required in (
                        ("Leave request", ("valid start date", "valid end date", "request details", "full name as your signature", "Tick the box")),
                        ("Resignation notice", ("valid effective date", "request details", "full name as your signature", "Tick the box")),
                    ):
                        form = tutor.locator("form").filter(has=tutor.get_by_role("heading", name=title, exact=True))
                        form.get_by_role("button", name="Submit confirmed form").click()
                        for text in required:
                            expect(form.get_by_role("alert")).to_contain_text(text)
                    assert db(lambda: Record.objects.count()) == 1
                    print("PASS required-field alerts appear for incomplete contract, leave and resignation forms; nothing incomplete is saved.", flush=True)

                page.goto(DJANGO + ADMIN_PATH + f"{row.id}/change/")
                expect(page.locator(".form-group.field-signed_name")).to_contain_text(SIGNER)
    finally:
        auth.shutdown()


if __name__ == "__main__":
    main()
