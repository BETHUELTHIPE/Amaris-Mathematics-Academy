"""The admin and its error pages link to the website named by PUBLIC_SITE_URL."""

from django.conf import settings
from django.contrib.auth import get_user_model
from django.test import RequestFactory, SimpleTestCase, TestCase, override_settings
from django.urls import reverse

from amaris_cms.error_views import error_400, error_429


@override_settings(
    STORAGES={
        **settings.STORAGES,
        "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
    }
)
class AdminWebsiteLinkTests(TestCase):
    def test_view_website_opens_this_sites_own_address(self):
        self.client.force_login(
            get_user_model().objects.create_superuser("link-admin", "link-admin@example.test", "unused-test-password")
        )
        response = self.client.get(reverse("admin:index"), secure=True)
        self.assertEqual(response.status_code, 200)
        self.assertRegex(
            response.content.decode(), rf'<a href="{settings.PUBLIC_SITE_URL}"[^>]*target="_blank"[^>]*>\s*View website'
        )
        self.assertNotContains(response, "chatgpt.site")


class ErrorPageWebsiteLinkTests(SimpleTestCase):
    @override_settings(PUBLIC_SITE_URL="https://academy.example.test")
    def test_return_to_website_uses_the_configured_address(self):
        for view in (error_400, error_429):
            with self.subTest(view=view.__name__):
                response = view(RequestFactory().get("/admin/"))
                self.assertContains(response, 'href="https://academy.example.test/"', status_code=response.status_code)
                self.assertNotContains(response, "chatgpt.site", status_code=response.status_code)
