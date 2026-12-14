"""Disposable real-browser release gate: PostgreSQL, Valkey and Celery; no AWS/email/PayFast changes."""

import os
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from unittest import skipUnless
from urllib.parse import urlsplit

from django.contrib.auth import get_user_model
from django.contrib.staticfiles.testing import StaticLiveServerTestCase
from django.core import mail
from django.core.files.storage import storages
from django.db import connection, connections
from django.test import override_settings
from django.urls import reverse
from django_otp.oath import TOTP
from django_otp.plugins.otp_totp.models import TOTPDevice

from amaris_cms.celery import app

from .models import DirectoryEntry, LearnerEnrollment, SchoolInvoice, SchoolMember, UploadJob

CODE_WORD = "Amaris-fixture-long-password-2048!"
STAFF = "synthetic-pilot-reviewer"
CONTACT = "institution-qa@example.test"
LEARNER = "synthetic-learner@example.test"

FILE_HEADER = (
    "first_name,last_name,date_of_birth,grade,learner_email,learner_cell,parent_name,parent_email,parent_cell\n"
)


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
    SCHOOLS_PORTAL_EMAIL_ENABLED=True,
    SCHOOLS_PORTAL_ORIGIN="https://stage-fixture.example.test",
    EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend",
    CACHES={"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache", "LOCATION": "pilot-e2e"}},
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

    def from_mail(self, subject):
        (message,) = [m for m in mail.outbox if subject in m.subject]
        urls = [
            line.split()[-1]
            for line in message.body.splitlines()
            if line.split() and line.split()[-1].startswith("https://stage-fixture.example.test/")
        ]
        self.assertEqual(len(urls), 1)
        url = urlsplit(urls[0])
        return self.live_server_url + url.path + (f"#{url.fragment}" if url.fragment else "")

    def login(self, page, identity):
        page.goto(self.path("school_portal:login"))
        page.locator("#id_username").fill(identity)
        page.locator("#id_password").fill(CODE_WORD)
        page.get_by_role("button", name="Sign in").click()

    def test_registration_through_paid_learner_sign_in(self):
        from playwright.sync_api import expect, sync_playwright

        self.db_thread = ThreadPoolExecutor(max_workers=1)
        self.addCleanup(self.db_thread.shutdown)
        self.assertIn("127.0.0.1", os.environ["AMARIS_PILOT_BROKER"])
        app.conf.broker_url = os.environ["AMARIS_PILOT_BROKER"]
        app.conf.result_backend = None
        person = get_user_model().objects.create_superuser(
            username=STAFF, password=CODE_WORD, email="staff@example.test"
        )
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
        with upload_worker():
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch(headless=True, executable_path=os.getenv("SCHOOL_BROWSER_PATH"))
                try:
                    school_page = browser.new_page()
                    school_page.goto(self.path("school_portal:register"))
                    school_page.locator("[data-directory-query]").fill(
                        "Polokwnae" if connection.vendor == "postgresql" else "Polokwane"
                    )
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

                    school_page.goto(self.from_mail("Verify your Amaris institution email"))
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

                    for grade, status in [("NCV Level 2", "Failed"), ("Grade 12", "Ready to confirm")]:
                        school_page.goto(upload)
                        school_page.locator("#id_file").set_input_files(
                            {
                                "name": "synthetic.csv",
                                "mimeType": "text/csv",
                                "buffer": (
                                    FILE_HEADER + f"Synthetic,Learner,2000-01-01,{grade},{LEARNER},,,,\n"
                                ).encode(),
                            }
                        )
                        school_page.locator("#id_consent").check()
                        school_page.get_by_role("button", name="Submit").click()
                        expect(school_page.get_by_text(status, exact=False)).to_be_visible()
                        if status == "Failed":
                            self.assertFalse(self.query(LearnerEnrollment.objects.exists))
                    school_page.get_by_role("button", name="Confirm or retry upload").click()
                    for _ in range(24):
                        if self.query(UploadJob.objects.filter(status=UploadJob.Status.SUCCEEDED).exists) and any(
                            "Set up your Amaris learner sign-in" in m.subject for m in mail.outbox
                        ):
                            break
                        school_page.wait_for_timeout(250)
                    school_page.reload()
                    expect(school_page.get_by_text("Succeeded. Rows: 1. Added: 1.", exact=False)).to_be_visible()
                    job = self.query(UploadJob.objects.get, status=UploadJob.Status.SUCCEEDED)
                    self.assertTrue(storages["uploads"].exists(job.original_key))

                    learner_page = browser.new_page()
                    learner_page.goto(self.from_mail("Set up your Amaris learner sign-in"))
                    learner_page.locator("#id_password").fill(CODE_WORD)
                    learner_page.locator("#id_repeat_password").fill(CODE_WORD)
                    learner_page.locator("#id_accept_terms").check()
                    learner_page.get_by_role("button", name="Set password").click()
                    expect(learner_page.get_by_role("heading", name="Password set")).to_be_visible()
                    learner = self.query(LearnerEnrollment.objects.select_related("account").get, learner_email=LEARNER)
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
                finally:
                    browser.close()
