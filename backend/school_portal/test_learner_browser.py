"""Optional real-browser probe. Only synthetic records and Django's in-memory mailbox."""

import os
import shutil
from unittest import skipUnless
from urllib.parse import urlsplit

from django.contrib.auth import get_user_model
from django.contrib.staticfiles.testing import StaticLiveServerTestCase
from django.core import mail
from django.test import override_settings
from django.urls import reverse
from django.utils import timezone

from .learner_setup import send_setup_invite
from .models import GradeLevel, Institution, LearnerEnrollment, UploadJob

PASSWORD = "Institution-setup-synthetic-xyz-7481!"


@skipUnless(os.getenv("RUN_SCHOOL_BROWSER_QA") == "1", "Set RUN_SCHOOL_BROWSER_QA=1 for a local Chromium smoke.")
@override_settings(
    SCHOOLS_PORTAL_ENABLED=True,
    SCHOOLS_DEPLOYMENT_ENV="staging",
    SCHOOLS_SETUP_LINKS_ENABLED=True,
    SCHOOLS_PORTAL_EMAIL_ENABLED=True,
    SCHOOLS_PORTAL_ORIGIN="https://mail-fixture.example.test",
    EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend",
    CACHES={"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}},
    STORAGES={
        "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
        "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
    },
    SESSION_COOKIE_SECURE=False,
    CSRF_COOKIE_SECURE=False,
    SECURE_SSL_REDIRECT=False,
)
class LearnerBrowserTest(StaticLiveServerTestCase):
    def test_fragment_form_creates_account_without_sending_fragment_in_any_url(self):
        from playwright.sync_api import expect, sync_playwright

        school = Institution.objects.create(
            name="Browser QA CET",
            identifier="124456789",
            province="GP",
            exam_body="CET",
            address="Synthetic",
            admin_name="QA",
            admin_email="qa@example.test",
            admin_cell="+27712345678",
            approved_at=timezone.now(),
            exam_body_verified_at=timezone.now(),
        )
        uploader = get_user_model().objects.create_user(username="browser-qa-staff")
        job = UploadJob.objects.create(
            school=school,
            uploaded_by=uploader,
            status=UploadJob.Status.SUCCEEDED,
            consent_at=timezone.now(),
            consent_version="fixture",
            confirmed_at=timezone.now(),
            original_filename="disposable.csv",
            sha256="0" * 64,
        )
        from datetime import date

        learner = LearnerEnrollment.objects.create(
            school=school,
            upload=job,
            first_name="Browser",
            last_name="Fixture",
            date_of_birth=date(2000, 1, 1),
            learner_email="learner-browser@example.test",
            grade=GradeLevel.objects.get(exam_body="CET", code="CET-L4"),
            minor_on_upload=False,
        )
        self.assertTrue(send_setup_invite(learner.pk))
        link = urlsplit(next(line for line in mail.outbox[-1].body.splitlines() if line.startswith("https://")))
        self.assertEqual(link.path, reverse("school_portal:learner-setup"))
        urls = []
        browser_path = os.getenv("SCHOOL_BROWSER_PATH") or shutil.which("chromium") or shutil.which("google-chrome")
        with sync_playwright() as pw:
            browser = pw.chromium.launch(executable_path=browser_path, headless=True, args=["--no-sandbox"])
            try:
                page = browser.new_page()
                page.on("request", lambda req: urls.append(req.url))
                page.goto(self.live_server_url + link.path + "#" + link.fragment)
                expect(page.get_by_role("button", name="Set password")).to_be_enabled()
                self.assertNotIn("#", page.url)
                page.locator("#id_password").fill(PASSWORD)
                page.locator("#id_repeat_password").fill(PASSWORD)
                page.locator("#id_accept_terms").check()
                with page.expect_response(lambda response: response.request.method == "POST") as sent:
                    page.get_by_role("button", name="Set password").click()
                self.assertEqual(sent.value.status, 200, page.locator("h1").first.inner_text())
                expect(page.get_by_role("heading", name="Password set")).to_be_visible()
            finally:
                browser.close()
        self.assertTrue(urls)
        self.assertTrue(all(link.fragment not in url for url in urls))
        learner.refresh_from_db()
        self.assertTrue(learner.account.check_password(PASSWORD))
