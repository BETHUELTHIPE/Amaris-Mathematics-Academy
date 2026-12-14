"""Disposable browser, PostgreSQL, Celery and loopback SMTP acceptance."""

import base64
import os
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from io import BytesIO
from unittest import skipUnless
from unittest.mock import patch
from urllib.parse import urlsplit

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.contrib.staticfiles.testing import StaticLiveServerTestCase
from django.core.files.storage import storages
from django.db import connections
from django.test import override_settings
from django.urls import reverse
from django_otp.oath import TOTP
from django_otp.plugins.otp_totp.models import TOTPDevice
from openpyxl import Workbook

from amaris_cms.celery import app

from .models import (
    ActivityEvent,
    DirectoryEntry,
    ExamBody,
    GradeLevel,
    LearnerEnrollment,
    LearnerSetupAdminNotice,
    LearnerSetupInvite,
    Pricing,
    SchoolInvoice,
    SchoolMember,
    UploadJob,
)
from .setup_admin_alerts import ADMIN_GROUP
from .setup_admin_alerts import SUBJECT as ADMIN_ALERT_SUBJECT
from .smtp_test_fixture import TestMailbox
from .test_academy_access import OWNER, fake_media_client, synthetic_course

CODE_WORD = "Amaris-fixture-long-password-2048!"
STAFF = "synthetic-pilot-reviewer"
CONTACT = "institution-qa@example.test"
LEARNER = "synthetic-learner@example.test"
ADULT_TWO = "second-adult@example.test"
MINOR = "minor-with-own-email@example.test"
GUARDIAN = "shared-guardian@example.test"
SETUP_SUBJECT = "Set up your Amaris learner sign-in"

# A generated 1-second VP8 colour card, never a real learner video.
# ffmpeg -f lavfi -i color=c=0x223344:s=80x48:r=10 -frames:v 10 -c:v libvpx -b:v 36k -an fixture.webm
SCHOOL_WEBM = base64.b64decode(
    "GkXfo59ChoEBQveBAULygQRC84EIQoKEd2VibUKHgQJChYECGFOAZwEAAAAAAALUEU2bdLpNu4tTq4QVSalmU6yBoU27i1OrhBZU"
    "rmtTrIHWTbuMU6uEElTDZ1OsggEjTbuMU6uEHFO7a1OsggK+7AEAAAAAAABZAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA"
    "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAVSalmsCrXsYMPQkBNgIxM"
    "YXZmNjEuNy4xMDNXQYxMYXZmNjEuNy4xMDNEiYhAj0AAAAAAABZUrmvIrgEAAAAAAAA/14EBc8WIqG17JHwHp6icgQAitZyDdW5k"
    "iIEAhoVWX1ZQOIOBASPjg4QF9eEA4JCwgVC6gTCagQJVsIRVuYEBElTDZ/tzc59jwIBnyJlFo4dFTkNPREVSRIeMTGF2ZjYxLjcu"
    "MTAzc3PWY8CLY8WIqG17JHwHp6hnyKFFo4dFTkNPREVSRIeUTGF2YzYxLjE5LjEwMSBsaWJ2cHhnyKFFo4hEVVJBVElPTkSHkzAw"
    "OjAwOjAxLjAwMDAwMDAwMAAfQ7Z1QRXngQCjuIEAAIAwAwCdASpQADAAAEcIhYWIhYSIAgICdaoCBsymRgF0x1f+AP7+3PD/uDM+"
    "rscP7mxzi2Qwo5aBAGQA0QEAARAQABgAGFgv9AAIhwAAo5aBAMgA0QEAARAQABgAGFgv9AAIhwAAo5aBASwA0QEAARAQABgAGFgv"
    "9AAIhwAAo5aBAZAA0QEAARAQABgAGFgv9AAIhwAAo5aBAfQA0QEAARAQABgAGFgv9AAIhwAAo5aBAlgA0QEAARAQABgAGFgv9AAI"
    "hwAAo5aBArwA0QEAARAQFGAAYWC/0AAiHAAAo5aBAyAA0QEAARAQABgAGFgv9AAIhwAAo5aBA4QA0QEAARAQABgAGFgv9AAIhwAA"
    "HFO7a5G7j7OBALeK94EB8YIBo/CBAw=="
)

FILE_HEADER = (
    "first_name,last_name,date_of_birth,grade,learner_email,learner_cell,parent_name,parent_email,parent_cell\n"
)


def synthetic_xlsx():
    workbook = Workbook()
    workbook.active.append(FILE_HEADER.strip().split(","))
    for row in (
        ("Synthetic", "AdultOne", "2000-01-01", "Grade 12", LEARNER, "", "", "", ""),
        ("Synthetic", "AdultTwo", "2000-02-01", "Grade 12", ADULT_TWO, "", "", "", ""),
        ("Synthetic", "OwnInbox", "2011-03-01", "Grade 12", MINOR, "", "Test guardian", "", "0712345678"),
        ("Synthetic", "SiblingOne", "2011-04-01", "Grade 12", "", "", "Test guardian", GUARDIAN, "0712345678"),
        ("Synthetic", "SiblingTwo", "2012-05-01", "Grade 12", "", "", "Test guardian", GUARDIAN, "0712345678"),
    ):
        workbook.active.append(row)
    output = BytesIO()
    workbook.save(output)
    return output.getvalue()


@contextmanager
def upload_worker():
    from celery.contrib.testing.worker import start_worker
    from celery.signals import task_postrun

    def close_worker_connections(**kwargs):
        # The solo worker owns a different thread's connections. Close them
        # here, not on the Django test runner thread before destroying its DB.
        connections.close_all()

    task_postrun.connect(close_worker_connections, weak=False)
    try:
        with start_worker(app, perform_ping_check=False, pool="solo", queues=["school_uploads"], loglevel="ERROR"):
            yield
    finally:
        task_postrun.disconnect(close_worker_connections)


@skipUnless(os.getenv("RUN_AMARIS_PILOT_E2E") == "1", "Opt-in disposable browser acceptance")
@override_settings(
    SCHOOLS_PORTAL_ENABLED=True,
    SCHOOLS_DEPLOYMENT_ENV="staging",
    SCHOOLS_SETUP_LINKS_ENABLED=True,
    SCHOOLS_SETUP_ADMIN_ALERTS_ENABLED=True,
    SCHOOLS_ACADEMY_ENABLED=True,
    SCHOOLS_ACADEMY_SYNTHETIC_ONLY=True,
    SCHOOLS_ACADEMY_VIDEO_REGION="eu-north-1",
    SCHOOLS_ACADEMY_VIDEO_BUCKET="school-test-media",
    SCHOOLS_ACADEMY_VIDEO_OWNER=OWNER,
    SCHOOLS_ACTIVITY_ENABLED=True,
    SCHOOLS_SYNTHETIC_ACTIVITY_ONLY=True,
    SCHOOLS_PORTAL_EMAIL_ENABLED=True,
    SCHOOLS_PORTAL_ORIGIN="https://stage-fixture.example.test",
    CACHES={
        "default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache", "LOCATION": "pilot-e2e"},
        "public_content": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache", "LOCATION": "pilot-public-e2e"},
    },
    STORAGES={
        "default": {"BACKEND": "django.core.files.storage.InMemoryStorage"},
        "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
        "uploads": {"BACKEND": "django.core.files.storage.InMemoryStorage"},
    },
    SESSION_COOKIE_SECURE=False,
    CSRF_COOKIE_SECURE=False,
    SECURE_SSL_REDIRECT=False,
)
class SchoolPilotBrowserTests(StaticLiveServerTestCase):
    def setUp(self):
        super().setUp()
        self.inbox = TestMailbox()
        self.addCleanup(self.inbox.close)
        settings = override_settings(
            EMAIL_BACKEND="django.core.mail.backends.smtp.EmailBackend",
            EMAIL_HOST="127.0.0.1",
            EMAIL_PORT=self.inbox.port,
            EMAIL_HOST_USER="",
            EMAIL_HOST_PASSWORD="",
            EMAIL_USE_TLS=False,
            EMAIL_USE_SSL=False,
            EMAIL_TIMEOUT=6,
            DEFAULT_FROM_EMAIL="no-reply@example.test",
        )
        settings.enable()
        self.addCleanup(settings.disable)

    def query(self, operation, **kwargs):
        # Playwright's synchronous driver has an event loop on this thread.
        def run():
            try:
                return operation(**kwargs)
            finally:
                connections.close_all()

        return self.db_thread.submit(run).result(timeout=15)

    def path(self, name, *args):
        return self.live_server_url + reverse(name, args=args)

    def mailbox_url(self, message):
        body = message.get_body(preferencelist=("plain",)).get_content()
        self.assertTrue(CODE_WORD not in body, "A fixture password must not appear in the email")
        urls = [
            line.split()[-1]
            for line in body.splitlines()
            if line.split() and line.split()[-1].startswith("https://stage-fixture.example.test/")
        ]
        self.assertEqual(len(urls), 1)
        url = urlsplit(urls[0])
        return body, self.live_server_url + url.path + (f"#{url.fragment}" if url.fragment else "")

    def from_mail(self, subject, recipient):
        ((_, message),) = [(to, msg) for to, msg in self.inbox.messages(subject) if to == (recipient,)]
        return self.mailbox_url(message)[1]

    def login(self, page, identity):
        page.goto(self.path("school_portal:login"))
        page.locator("#id_username").fill(identity)
        page.locator("#id_password").fill(CODE_WORD)
        page.get_by_role("button", name="Sign in").click()

    def test_manual_registration_preserves_reported_emis_without_approving_access(self):
        from playwright.sync_api import expect, sync_playwright

        self.db_thread = ThreadPoolExecutor(max_workers=1)
        self.addCleanup(self.db_thread.shutdown)
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=True, executable_path=os.getenv("SCHOOL_BROWSER_PATH"))
            try:
                manual = browser.new_page(viewport={"width": 390, "height": 844})
                manual.goto(self.path("school_portal:register"))
                expect(manual.locator("#id_reported_identifier")).to_be_hidden()
                manual.locator("#id_unlisted").check()
                expect(manual.locator("#id_reported_identifier")).to_be_visible()
                expect(manual.locator("[data-directory-query]")).to_be_disabled()
                manual.locator("#id_province").select_option("GP")
                manual.locator("#id_sector").select_option("PUBLIC")
                manual.locator("#id_exam_body").select_option("CAPS")
                manual_email = "manual-school-office@example.test"
                for field, value in {
                    "name": "Synthetic unlisted school",
                    "reported_identifier": "123456789",
                    "town": "Pretoria",
                    "address": "Disposable campus address",
                    "admin_name": "Synthetic office",
                    "admin_email": manual_email,
                    "admin_cell": "+27712345678",
                    "password": CODE_WORD,
                }.items():
                    manual.locator(f"#id_{field}").fill(value)
                manual.get_by_role("button", name="Register or request access").click()
                expect(manual.get_by_role("heading", name="Check your school email")).to_be_visible()
                pending = self.query(SchoolMember.objects.select_related("school").get, email=manual_email)
                self.assertEqual(pending.school.reported_identifier, "123456789")
                self.assertTrue(pending.school.identifier.startswith("PENDING-"))
                self.assertIsNone(pending.school.approved_at)
                self.assertFalse(pending.active)

                manual.goto(self.from_mail("Verify your Amaris institution email", manual_email))
                manual.get_by_role("button", name="Verify school email").click()
                expect(manual.get_by_role("heading", name="Institution email verified")).to_be_visible()
                self.login(manual, manual_email)
                self.assertEqual(manual.goto(self.path("school_portal:dashboard", pending.school_id)).status, 404)
            finally:
                browser.close()

    def test_registration_through_paid_learner_sign_in(self):
        from playwright.sync_api import expect, sync_playwright

        self.db_thread = ThreadPoolExecutor(max_workers=1)
        self.addCleanup(self.db_thread.shutdown)
        self.assertIn("127.0.0.1", os.environ["AMARIS_PILOT_BROKER"])
        app.conf.broker_url = os.environ["AMARIS_PILOT_BROKER"]
        app.conf.result_backend = None
        # TransactionTestCase flushes migration seed rows between browser scenarios.
        GradeLevel.objects.update_or_create(
            exam_body=ExamBody.IEB,
            code="12",
            defaults={"label": "Grade 12", "sort_order": 12, "active": True},
        )
        Pricing.objects.update_or_create(exam_body=ExamBody.IEB, defaults={"active": True})
        person = get_user_model().objects.create_superuser(
            username=STAFF, password=CODE_WORD, email="staff@example.test"
        )
        person.groups.add(Group.objects.get_or_create(name=ADMIN_GROUP)[0])
        device = TOTPDevice.objects.create(user=person, name="fixture-only", confirmed=True)
        fixture = DirectoryEntry.objects.create(
            source="DBE",
            source_key="100200300",
            official_identifier="100200300",
            name="Polokwane Primary",
            town="Polokwane",
            province="LP",
            sector="PUBLIC",
            exam_body="CAPS",
            exam_source="DEFAULT",
            status="OPEN",
            kind="SCHOOL",
            claimable=True,
            source_period="2025-Q3",
            source_url="https://www.education.gov.za/EMIS/EMISDownloads/tabid/466/Default.aspx",
        )
        course, included_lesson = synthetic_course(
            media_key="academy-media/videos/5782f36a21b44a91a89e4d2a663a4dd1.webm"
        )
        excluded_course, excluded_lesson = synthetic_course("school-qa-outside-plan", included=False)
        with upload_worker():
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch(headless=True, executable_path=os.getenv("SCHOOL_BROWSER_PATH"))
                try:
                    school_page = browser.new_page()
                    school_page.goto(self.path("school_portal:register"))
                    school_page.locator("[data-directory-query]").fill("100200300")
                    school_page.get_by_role("button", name="Polokwane Primary", exact=False).click()
                    expect(school_page.locator("[data-directory-selection]")).to_have_value(str(fixture.pk))
                    school_page.locator("#id_exam_body").select_option("IEB")
                    for field, value in {
                        "address": "Disposable campus address",
                        "admin_name": "Synthetic office",
                        "admin_email": CONTACT,
                        "admin_cell": "+27712345678",
                        "password": CODE_WORD,
                    }.items():
                        school_page.locator(f"#id_{field}").fill(value)
                    school_page.get_by_role("button", name="Register or request access").click()
                    expect(school_page.get_by_role("heading", name="Check your school email")).to_be_visible()
                    member = self.query(SchoolMember.objects.select_related("school").get, email=CONTACT)
                    institution = member.school
                    self.assertTrue(institution.needs_exam_review)
                    self.assertIsNone(institution.approved_at)

                    school_page.goto(self.from_mail("Verify your Amaris institution email", CONTACT))
                    school_page.get_by_role("button", name="Verify school email").click()
                    expect(school_page.get_by_role("heading", name="Institution email verified")).to_be_visible()
                    self.login(school_page, CONTACT)
                    upload = self.path("school_portal:dashboard", institution.pk)
                    self.assertEqual(school_page.goto(upload).status, 404)

                    review = self.path("admin:school_portal_institution_claim", institution.pk)
                    staff_page = browser.new_page()
                    self.login(staff_page, STAFF)
                    self.assertEqual(staff_page.goto(review).status, 403)
                    staff_page.goto(self.path("school_portal:staff-mfa"))
                    staff_page.locator("#id_otp_device").select_option(device.persistent_id)
                    totp = TOTP(device.bin_key, device.step, device.t0, device.digits, device.drift)
                    staff_page.locator("#id_otp_token").fill(f"{totp.token():0{device.digits}d}")
                    staff_page.get_by_role("button", name="Submit").click()
                    staff_page.goto(review)
                    staff_page.locator("#id_member").select_option(str(member.pk))
                    staff_page.locator("#id_exam_body").select_option("IEB")
                    staff_page.get_by_role("button", name="Verify classification and primary claim").click()
                    self.query(institution.refresh_from_db)
                    self.assertEqual(institution.primary_claimant_id, member.pk)
                    self.assertIsNotNone(institution.exam_body_verified_at)

                    for filename, mime_type, payload, status in [
                        (
                            "invalid.csv",
                            "text/csv",
                            (FILE_HEADER + f"Synthetic,Learner,2000-01-01,NCV Level 2,{LEARNER},,,,\n").encode(),
                            "Failed",
                        ),
                        (
                            "synthetic.xlsx",
                            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                            synthetic_xlsx(),
                            "Ready to confirm",
                        ),
                    ]:
                        school_page.goto(upload)
                        school_page.locator("#id_file").set_input_files(
                            {"name": filename, "mimeType": mime_type, "buffer": payload}
                        )
                        school_page.locator("#id_consent").check()
                        school_page.get_by_role("button", name="Submit").click()
                        expect(school_page.get_by_text(status, exact=False)).to_be_visible()
                        self.assertFalse(self.query(LearnerEnrollment.objects.exists))
                        self.assertFalse(self.inbox.messages(SETUP_SUBJECT))
                    school_page.get_by_role("button", name="Confirm or retry upload").click()
                    for _ in range(80):
                        if (
                            len(self.inbox.messages(SETUP_SUBJECT)) >= 5
                            and self.query(
                                LearnerSetupInvite.objects.filter(delivery=LearnerSetupInvite.Delivery.SENT).count
                            )
                            == 5
                        ):
                            break
                        school_page.wait_for_timeout(250)
                    school_page.reload()
                    expect(school_page.get_by_text("Succeeded. Rows: 5. Added: 5.", exact=False)).to_be_visible()
                    job = self.query(UploadJob.objects.get, status=UploadJob.Status.SUCCEEDED)
                    self.assertTrue(storages["uploads"].exists(job.original_key))
                    self.assertTrue(storages["uploads"].exists(job.converted_key))

                    messages = self.inbox.messages(SETUP_SUBJECT)
                    self.assertEqual(
                        Counter(to for to, _ in messages),
                        {
                            (LEARNER,): 1,
                            (ADULT_TWO,): 1,
                            (MINOR,): 1,
                            (GUARDIAN,): 2,
                        },
                    )
                    learners = self.query(lambda: list(LearnerEnrollment.objects.filter(upload_id=job.pk)))
                    self.assertEqual(len(learners), 5)
                    self.assertTrue(all(learner.account_id is None for learner in learners))
                    expected = {
                        f"learner-{learner.pk.hex}": learner.learner_email or learner.parent_email
                        for learner in learners
                    }
                    self.assertFalse(self.inbox.messages(ADMIN_ALERT_SUBJECT))
                    setup_links = set()
                    for to, message in messages:
                        body, url = self.mailbox_url(message)
                        names = [
                            line.removeprefix("Sign-in username: ")
                            for line in body.splitlines()
                            if line.startswith("Sign-in username: ")
                        ]
                        self.assertEqual(len(names), 1)
                        self.assertEqual(to, (expected.pop(names[0]),))
                        self.assertTrue(urlsplit(url).fragment and url not in setup_links)
                        setup_links.add(url)
                        page = browser.new_page()
                        page.goto(url)
                        page.locator("#id_password").fill(CODE_WORD)
                        page.locator("#id_repeat_password").fill(CODE_WORD)
                        page.locator("#id_accept_terms").check()
                        page.get_by_role("button", name="Set password").click()
                        expect(page.get_by_role("heading", name="Password set")).to_be_visible()
                        page.close()
                    self.assertFalse(expected)
                    self.assertEqual(self.query(LearnerSetupInvite.objects.filter(consumed_at__isnull=False).count), 5)
                    print("SCHOOL_XLSX_ALL_FIVE_TEST_INBOXES_DELIVERED_AND_SETUP_LINKS_REDEEMED", flush=True)
                    learner_page = browser.new_page()
                    learner = self.query(LearnerEnrollment.objects.select_related("account").get, learner_email=LEARNER)
                    for _ in range(80):
                        if (
                            len(self.inbox.messages(ADMIN_ALERT_SUBJECT)) >= 5
                            and self.query(
                                LearnerSetupAdminNotice.objects.filter(status=LearnerSetupAdminNotice.Status.SENT).count
                            )
                            == 5
                        ):
                            break
                        learner_page.wait_for_timeout(250)
                    notices = self.inbox.messages(ADMIN_ALERT_SUBJECT)
                    self.assertEqual(Counter(to for to, _ in notices), {(person.email,): 5})
                    for _, notice in notices:
                        body = notice.get_body(preferencelist=("plain",)).get_content()
                        self.assertIn("/admin/school_portal/learnerenrollment/", body)
                        self.assertTrue(all(urlsplit(link).fragment not in body for link in setup_links))
                        self.assertTrue(CODE_WORD not in body and LEARNER not in body and GUARDIAN not in body)
                    audit = staff_page.goto(self.path("admin:school_portal_learnerenrollment_change", learner.pk))
                    self.assertEqual(audit.status, 200)
                    expect(staff_page.get_by_text("Setup link successfully used at", exact=False)).to_be_visible()
                    expect(
                        staff_page.get_by_text("Accepted by mail server; inbox placement not verified")
                    ).to_be_visible()
                    expect(staff_page.get_by_text("Accepted by mail server: 1", exact=True)).to_be_visible()
                    print("SCHOOL_FIVE_SETUP_ADMIN_ALERTS_AND_PRIVATE_AUDIT_VERIFIED", flush=True)
                    login_route = self.path("school_portal:learner-login")

                    for paid in (False, True):
                        if paid:
                            school_page.goto(self.path("school_portal:payments", institution.pk))
                            school_page.get_by_role("button", name="Calculate school invoice").click()
                            invoice = self.query(SchoolInvoice.objects.get, school=institution)
                            staff_page.goto(self.path("admin:school_portal_invoice_settle", invoice.pk))
                            staff_page.locator("#id_amount").fill(str(invoice.total))
                            staff_page.locator("#id_external_reference").fill("EFT-FIXTURE-NOT-A-PAYMENT")
                            staff_page.get_by_role("button", name="Submit").click()
                            self.query(invoice.refresh_from_db)
                            self.assertIsNotNone(invoice.paid_at)
                        learner_page.goto(login_route)
                        learner_page.locator("#id_username").fill(learner.account.username)
                        learner_page.locator("#id_password").fill(CODE_WORD)
                        learner_page.get_by_role("button", name="Sign in").click()
                        if paid:
                            expect(learner_page.get_by_text("Your school-funded seat is active.")).to_be_visible()
                        else:
                            expect(learner_page.get_by_text("Could not sign in.", exact=False)).to_be_visible()
                    learner_page.get_by_role("link", name="Open included Academy courses").click()
                    expect(learner_page.get_by_role("heading", name="Included Academy courses")).to_be_visible()
                    learner_page.get_by_role("link", name=course.title, exact=True).click()
                    learner_page.get_by_role("link", name=included_lesson.title, exact=True).click()
                    expect(learner_page.get_by_role("heading", name=included_lesson.title, exact=True)).to_be_visible()
                    route = self.path("school_portal:academy-video", course.pk, included_lesson.pk)
                    sdk = fake_media_client(SCHOOL_WEBM)
                    with patch("school_portal.school_academy_media._client", return_value=sdk):
                        self.assertEqual(learner_page.request.get(route, headers={"Range": "bytes=0-3"}).status, 206)
                        self.assertEqual(
                            learner_page.request.get(route, headers={"Range": "bytes=4-7"}).body(), SCHOOL_WEBM[4:8]
                        )
                        video = learner_page.locator("video")
                        video.evaluate("player => { player.muted = true; return player.play(); }")
                        learner_page.wait_for_function(
                            "document.querySelector('video').currentTime > 0.05", timeout=12000
                        )
                        video.evaluate("player => player.pause()")
                        self.assertEqual(video.evaluate("player => player.videoWidth"), 80)
                        allowed_gets = sdk.get_object.call_count
                        self.assertGreaterEqual(allowed_gets, 3)
                        other = browser.new_page()
                        self.assertEqual(other.request.get(route, headers={"Range": "bytes=0-3"}).status, 404)
                        self.assertEqual(
                            learner_page.goto(
                                self.path("school_portal:academy-lesson", excluded_course.pk, excluded_lesson.pk)
                            ).status,
                            404,
                        )
                        self.assertEqual(sdk.get_object.call_count, allowed_gets)
                    events = self.query(
                        lambda: list(
                            ActivityEvent.objects.filter(user_id=learner.account_id).values_list(
                                "event_type", flat=True
                            )
                        )
                    )
                    self.assertIn("lesson_opened", events)
                    self.assertEqual(events.count("video_requested"), 1)
                    self.assertNotIn("video_watched", events)
                    print("SCHOOL_PAID_ACADEMY_BROWSER_PRIVATE_VIDEO_PLAYBACK_VERIFIED", flush=True)
                finally:
                    browser.close()
