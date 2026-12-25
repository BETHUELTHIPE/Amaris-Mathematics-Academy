from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase, override_settings
from django.urls import reverse

from amaris_cms.admin_sign_in import LIMIT

LOCAL = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache", "LOCATION": "admin-sign-in"}}


@override_settings(CACHES=LOCAL)
class AdminSignInLimitTests(TestCase):
    password = "Right-Horse-Battery-9"

    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        get_user_model().objects.create_superuser("guarded", password=self.password)

    def attempt(self, password, address="10.0.0.1"):
        data = {"username": "guarded", "password": password, "next": reverse("admin:index")}
        return self.client.post(reverse("admin:login"), data, secure=True, HTTP_X_FORWARDED_FOR=address)

    def test_guessing_is_stopped_for_that_address_only(self):
        with self.assertLogs("amaris.security", "WARNING") as log:
            for _ in range(LIMIT):
                self.assertContains(self.attempt("wrong"), "Please enter the correct username")
            self.assertContains(self.attempt(self.password), "Too many wrong sign-in attempts")
        self.assertEqual(len([line for line in log.output if "admin_sign_in_failed" in line]), LIMIT)
        self.assertIn("admin_sign_in_blocked", log.output[-1])
        self.assertNotIn("guarded", "".join(log.output))
        self.assertEqual(self.attempt(self.password, "10.0.0.2").status_code, 302)

    def test_a_made_up_first_address_does_not_get_around_it(self):
        with self.assertLogs("amaris.security", "WARNING"):
            for n in range(LIMIT):
                self.attempt("wrong", f"192.0.2.{n}, 10.0.0.1")
            self.assertContains(self.attempt(self.password), "Too many wrong sign-in attempts")

    def test_only_a_real_sign_in_clears_the_count(self):
        with self.assertLogs("amaris.security", "WARNING"):
            for _ in range(LIMIT - 1):
                self.attempt("wrong")
            self.attempt("")
            self.attempt("wrong")
            self.assertContains(self.attempt(self.password), "Too many wrong sign-in attempts")
        cache.clear()
        with self.assertLogs("amaris.security", "WARNING"):
            for _ in range(LIMIT - 1):
                self.attempt("wrong")
            self.assertEqual(self.attempt(self.password).status_code, 302)
            self.client.logout()
            self.assertContains(self.attempt("wrong"), "Please enter the correct username")
            self.assertEqual(self.attempt(self.password).status_code, 302)


class ApiDescriptionAccessTests(TestCase):
    def test_only_staff_see_the_list_of_api_addresses(self):
        for name in ("schema", "api-docs"):
            self.assertIn(self.client.get(reverse(name), secure=True).status_code, (401, 403))
        self.client.force_login(get_user_model().objects.create_superuser("reader", password="x"))
        for name in ("schema", "api-docs"):
            self.assertEqual(self.client.get(reverse(name), secure=True).status_code, 200)
