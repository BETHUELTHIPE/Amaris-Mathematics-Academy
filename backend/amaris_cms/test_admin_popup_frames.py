from django.contrib.auth.models import Group, User
from django.test import TestCase, override_settings
from django.urls import reverse

from content.models import CourseCategory


@override_settings(SECURE_SSL_REDIRECT=False)
class AdminPopupFrameTests(TestCase):
    def setUp(self):
        self.category = CourseCategory.objects.create(name="Popup category", slug="popup-category")
        self.change_url = reverse("admin:content_coursecategory_change", args=[self.category.pk])
        self.add_url = reverse("admin:content_coursecategory_add")
        self.publisher = User.objects.create_user("popup-publisher", password="x", is_staff=True)
        self.publisher.groups.add(Group.objects.get(name="Academy Content Publishers"))
        self.client.force_login(self.publisher)

    def test_category_popups_can_open_inside_the_course_form(self):
        for url in (self.change_url, self.add_url):
            with self.subTest(url=url):
                response = self.client.get(url, {"_to_field": "id", "_popup": "1"})
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response["X-Frame-Options"], "SAMEORIGIN")

    def test_saving_a_category_in_the_popup_can_report_back(self):
        response = self.client.post(
            f"{self.add_url}?_to_field=id&_popup=1",
            {"name": "Added", "slug": "added", "order": "0", "is_active": "on", "_popup": "1", "_to_field": "id"},
        )
        self.assertEqual(response.status_code, 200)
        self.assertTrue(CourseCategory.objects.filter(slug="added").exists())
        self.assertEqual(response["X-Frame-Options"], "SAMEORIGIN")

    def test_every_other_page_still_refuses_framing(self):
        for url in (self.change_url, reverse("admin:index"), "/api/v1/courses/?_popup=1"):
            with self.subTest(url=url):
                self.assertEqual(self.client.get(url)["X-Frame-Options"], "DENY")
