"""The admin's sign-in page, grouped menu and home page figures."""

import uuid

from django.conf import settings
from django.contrib import admin
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.test import TestCase, override_settings
from django.urls import reverse

from content.models import ContactEnquiry
from content.templatetags.admin_workspace import GROUPS


@override_settings(
    STORAGES={
        **settings.STORAGES,
        "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
    }
)
class AdminWorkspaceTests(TestCase):
    def setUp(self):
        self.home = reverse("admin:index")
        self.password = f"Pass-{uuid.uuid4()}"

    def sign_in(self, *permissions, superuser=False):
        user = get_user_model().objects.create_user(
            "workspace", password=self.password, is_staff=True, is_superuser=superuser
        )
        user.user_permissions.set(Permission.objects.filter(codename__in=permissions))
        self.client.force_login(user)

    def enquiry(self, status):
        ContactEnquiry.objects.create(name="A", email="a@example.test", subject="S", message="M", status=status)

    def menu(self, page):
        return page.content.decode().split('id="jazzy-sidebar"')[1].split("</aside>")[0]

    def test_each_record_type_has_exactly_one_place_in_the_menu(self):
        placed = [key for _, _, _, keys in GROUPS for key in keys]
        registered = {model._meta.label_lower for model in admin.site._registry}
        self.assertEqual(len(placed), len(set(placed)))
        self.assertEqual(set(placed), registered)

    def test_the_menu_opens_every_list(self):
        self.sign_in(superuser=True)
        page = self.client.get(self.home, secure=True)
        menu = self.menu(page)
        lists = [model["admin_url"] for app in page.context["available_apps"] for model in app["models"]]
        self.assertGreater(len(lists), 40)
        for url in lists:
            with self.subTest(url=url):
                self.assertTrue(f'href="{url}"' in menu)
        self.assertIn(f'href="{reverse("admin:amaris_student_workflows")}"', menu)

    def test_the_menu_offers_airflow_only_while_it_is_connected(self):
        self.sign_in(superuser=True)
        link = f'href="{reverse("admin:amaris_airflow_runs")}"'
        for database, shown in (("", False), ("postgresql://reader@db/airflow", True)):
            with override_settings(AIRFLOW_DASHBOARD_DATABASE_URL=database):
                self.assertEqual(link in self.menu(self.client.get(self.home, secure=True)), shown)

    def test_a_limited_staff_member_sees_only_their_own_work(self):
        self.enquiry("new")
        self.sign_in("view_contactenquiry")
        page = self.client.get(self.home, secure=True)
        self.assertContains(page, "New enquiries")
        for hidden in ("Class requests", "Latest course payments", "Next live classes", "Add a course", "Tutor pay"):
            self.assertNotContains(page, hidden)
        self.assertNotContains(page, reverse("admin:amaris_monitoring_home"))

    def test_a_waiting_figure_matches_the_list_it_opens(self):
        for status in ("new", "new", "resolved"):
            self.enquiry(status)
        self.sign_in(superuser=True)
        page = self.client.get(self.home, secure=True)
        url = f"{reverse('admin:content_contactenquiry_changelist')}?status__exact=new"
        self.assertRegex(page.content.decode(), rf'href="{url.replace("?", "[?]")}">\s*<strong>2</strong>')
        self.assertEqual(self.client.get(url, secure=True).context["cl"].result_count, 2)

    def test_signing_in_without_a_destination_opens_the_home_page(self):
        get_user_model().objects.create_superuser("workspace", password=self.password)
        login = reverse("admin:login")
        page = self.client.get(login, secure=True)
        self.assertContains(page, f'name="next" value="{self.home}"')
        answer = self.client.post(
            login, {"username": "workspace", "password": self.password, "next": page.context["next"]}, secure=True
        )
        self.assertRedirects(answer, self.home, fetch_redirect_response=False)

    def test_a_wrong_password_is_explained(self):
        page = self.client.post(reverse("admin:login"), {"username": "nobody", "password": "wrong"}, secure=True)
        self.assertContains(page, "Please enter the correct username and password")
