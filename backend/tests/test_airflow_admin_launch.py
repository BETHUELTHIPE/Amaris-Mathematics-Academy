from types import SimpleNamespace

from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied
from django.test import RequestFactory, TestCase, override_settings
from django.urls import reverse

from amaris_cms.monitoring_admin import AmarisAdminSite, _airflow_ui_url


@override_settings(MONITORING_CONSOLE_ENABLED=False, ALLOWED_HOSTS=["testserver"])
class AirflowAdminLaunchTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        users = get_user_model()
        cls.superuser = users.objects.create_superuser(username="airflow-qa-admin", password="only-used-in-the-test-db")
        cls.staff = users.objects.create_user(username="airflow-qa-staff", is_staff=True)

    def setUp(self):
        self.factory = RequestFactory()
        self.site = AmarisAdminSite()

    def request(self, **flags):
        req = self.factory.get(reverse("admin:amaris_monitoring_home"))
        operator = {
            "is_authenticated": True,
            "is_active": True,
            "is_staff": True,
            "is_superuser": True,
        }
        req.user = SimpleNamespace(**{**operator, **flags})
        return req

    def test_default_disabled_even_when_url_present(self):
        with override_settings(AIRFLOW_UI_ENABLED=False, AIRFLOW_UI_URL="https://staging.example.com/airflow/"):
            self.assertEqual(_airflow_ui_url(), "")
            self.client.force_login(self.superuser)
            response = self.client.get(reverse("admin:amaris_monitoring_home"), secure=True)
            self.assertEqual(response.context_data["airflow_ui_url"], "")
            self.assertContains(response, "Airflow UI is not connected")
            self.assertNotContains(response, "Open Airflow UI")

    def test_safe_https_link_opens_separately_for_superuser(self):
        self.client.force_login(self.superuser)
        for value in ("https://staging.example.com/airflow/", "https://192.0.2.12:443/airflow", "/airflow/"):
            with self.subTest(value=value), override_settings(AIRFLOW_UI_ENABLED=True, AIRFLOW_UI_URL=value):
                response = self.client.get(reverse("admin:amaris_monitoring_home"), secure=True)
                self.assertEqual(response.context_data["airflow_ui_url"], value)
                self.assertContains(response, "Open Airflow UI")
                self.assertContains(response, 'rel="noopener noreferrer"')
                self.assertContains(response, "Sign in to Airflow with your own account.")
                self.assertNotContains(response, "<iframe")

    def test_reject_untrusted_or_ambiguous_urls(self):
        for value in (
            "",
            "http://example.com",
            "//example.com",
            "/admin/",
            "/airflow",
            "/airflow//",
            "/airflow/?next=evil",
            "/airflow/#fragment",
            "javascript:alert(1)",
            "https://user:secret@example.com",
            "https://example.com:8443",
            "https://example.com/?token=secret",
            "https://example.com/#fragment",
            "https://example.com/airflow/../admin",
            "https://example.com//airflow",
            "https://bad_host.example.com/airflow",
            "https://example.com/airflow\n",
            "https://example.com/airflow%2f",
        ):
            with self.subTest(value=value), override_settings(AIRFLOW_UI_ENABLED=True, AIRFLOW_UI_URL=value):
                self.assertEqual(_airflow_ui_url(), "")

    @override_settings(AIRFLOW_UI_ENABLED=True, AIRFLOW_UI_URL="https://staging.example.com/airflow/")
    def test_anonymous_staff_non_staff_and_inactive_operators_are_denied(self):
        for denied in (
            {"is_authenticated": False},
            {"is_superuser": False},
            {"is_staff": False},
            {"is_active": False},
        ):
            with self.subTest(denied=denied), self.assertRaises(PermissionDenied):
                self.site.monitoring_home(self.request(**denied))

    @override_settings(AIRFLOW_UI_ENABLED=True, AIRFLOW_UI_URL="https://staging.example.com/airflow/")
    def test_live_admin_route_redirects_anonymous_and_denies_staff(self):
        url = reverse("admin:amaris_monitoring_home")
        self.assertEqual(self.client.get(url, secure=True).status_code, 302)
        self.client.force_login(self.staff)
        self.assertEqual(self.client.get(url, secure=True).status_code, 403)

    @override_settings(AIRFLOW_UI_ENABLED=True, AIRFLOW_UI_URL="https://staging.example.com/airflow/")
    def test_proxy_access_is_status_only_and_requires_current_superuser(self):
        url = reverse("admin:amaris_airflow_access")
        self.assertEqual(self.client.get(url, secure=True).status_code, 403)
        self.client.force_login(self.staff)
        self.assertEqual(self.client.get(url, secure=True).status_code, 403)
        self.client.force_login(self.superuser)
        for method in (self.client.get, self.client.head):
            response = method(url, secure=True)
            self.assertEqual(response.status_code, 204)
            self.assertEqual(response.content, b"")
            self.assertIn("no-store", response["Cache-Control"])
        self.assertEqual(self.client.post(url, secure=True).status_code, 405)
        with override_settings(AIRFLOW_UI_URL="/airflow/"):
            self.assertEqual(self.client.get(url, secure=True).status_code, 204)
        with override_settings(AIRFLOW_UI_ENABLED=False):
            self.assertEqual(self.client.get(url, secure=True).status_code, 403)
        with override_settings(AIRFLOW_UI_URL="http://staging.example.com/airflow/"):
            self.assertEqual(self.client.get(url, secure=True).status_code, 403)
