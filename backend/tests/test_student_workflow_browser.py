"""Admin browser acceptance of scoped read-only student workflow monitoring."""

import os
import uuid
from concurrent.futures import ThreadPoolExecutor
from unittest import skipUnless

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.db import connections
from django.test import LiveServerTestCase, override_settings
from django.urls import reverse

from content.models import StudentRecord


@skipUnless(os.environ.get("CHROME"), "Chrome is provided by the dedicated browser QA job")
@override_settings(
    AIRFLOW_UI_ENABLED=True,
    AIRFLOW_UI_URL="https://ops.example.test/airflow/",
    SECURE_SSL_REDIRECT=False,
    CSRF_COOKIE_SECURE=False,
    SESSION_COOKIE_SECURE=False,
)
class StudentWorkflowBrowserTests(LiveServerTestCase):
    def test_filter_persists_in_fresh_fragment_and_airflow_link_stays_separate(self):
        from playwright.sync_api import expect, sync_playwright

        get_user_model().objects.create_superuser("browser-operator", password="qa-disposable-only-password")
        teacher = get_user_model().objects.create_user("browser-tutor", first_name="Workflow", last_name="Tutor")
        Group.objects.get_or_create(name="Tutors")[0].user_set.add(teacher)
        one = StudentRecord.objects.create(
            supabase_user_id=uuid.uuid4(),
            email="one@example.test",
            first_name="Browser",
            last_name="Learner One",
        )
        StudentRecord.objects.create(
            supabase_user_id=uuid.uuid4(),
            email="two@example.test",
            first_name="Browser",
            last_name="Learner Two",
        )
        start = self.live_server_url + reverse("admin:amaris_student_workflows")
        with sync_playwright() as p:
            browser = p.chromium.launch(executable_path=os.environ["CHROME"], args=["--no-sandbox"])
            try:
                page = browser.new_page(viewport={"width": 390, "height": 844})
                page.goto(start)
                page.locator('input[name="username"]').fill("browser-operator")
                page.locator('input[name="password"]').fill("qa-disposable-only-password")
                page.locator('input[name="password"]').press("Enter")
                expect(page.get_by_role("link", name="Open Airflow UI")).to_have_attribute(
                    "href", "https://ops.example.test/airflow/"
                )
                expect(page.get_by_role("link", name="Open Airflow UI")).to_have_attribute("target", "_blank")
                expect(page.locator("iframe")).to_have_count(0)
                input_field = page.get_by_label("Student profile ID")
                input_field.fill(str(one.pk))
                page.get_by_role("button", name="View student workflows").click()
                expect(page.get_by_role("link", name="Show workflow records for Browser Learner One")).to_be_visible()
                expect(page.get_by_text("Browser Learner Two", exact=True)).to_have_count(0)

                def change_fixture_profile():
                    try:
                        StudentRecord.objects.filter(pk=one.pk).update(is_active=False)
                    finally:
                        connections.close_all()

                with ThreadPoolExecutor(max_workers=1) as executor:
                    executor.submit(change_fixture_profile).result(timeout=10)
                filter_form = page.get_by_role("form", name="Filter by student")
                expect(filter_form).to_be_visible()
                toggle = page.get_by_role("button", name="Pause live refresh")
                toggle.click()
                with page.expect_response(lambda response: "fragment=1" in response.url) as poll:
                    page.get_by_role("button", name="Resume live refresh").click()
                response = poll.value
                assert f"student={one.pk}" in response.url
                assert response.headers.get("x-amaris-workflow-fragment") == "1"
                expect(page.get_by_text("Inactive profile", exact=True)).to_be_visible()
                expect(page.get_by_text("STEP 1", exact=True).first).to_be_visible()
                expect(page.get_by_text("Workflow progress at a glance", exact=True)).to_be_visible()
                expect(page.get_by_text("Browser Learner Two", exact=True)).to_have_count(0)
                page.goto(self.live_server_url + reverse("admin:amaris_tutor_workflows"))
                expect(page.get_by_text("Workflow Tutor", exact=True)).to_be_visible()
                expect(page.get_by_text("STEP 3", exact=True).first).to_be_visible()
                expect(page.get_by_text("Workflow progress at a glance", exact=True)).to_be_visible()
                assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
            finally:
                browser.close()
