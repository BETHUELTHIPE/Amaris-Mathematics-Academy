from datetime import date

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.test import Client, TestCase, override_settings
from django.urls import reverse

from .drafts import generate
from .models import CampaignBrief


class HTTPSClient(Client):
    def get(self, path, *args, **kwargs):
        kwargs.setdefault("secure", True)
        return super().get(path, *args, **kwargs)

    def post(self, path, *args, **kwargs):
        kwargs.setdefault("secure", True)
        return super().post(path, *args, **kwargs)


@override_settings(
    ALLOWED_HOSTS=["testserver"],
    STORAGES=settings.STORAGES | {"staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"}},
)
class CampaignWorkflowTests(TestCase):
    client_class = HTTPSClient
    fixtures = ["example_marketing_draft.json"]

    @classmethod
    def setUpTestData(cls):
        cls.admin = get_user_model().objects.create_superuser("marketing-test", password="test")
        cls.staff = get_user_model().objects.create_user("marketing-staff", is_staff=True, password="test")
        cls.staff.user_permissions.add(Permission.objects.get(codename="view_campaignbrief"))
        cls.brief = CampaignBrief.objects.get()
        cls.list_url = reverse("admin:marketing_campaignbrief_changelist")
        cls.add_url = reverse("admin:marketing_campaignbrief_add")
        cls.change_url = reverse("admin:marketing_campaignbrief_change", args=[cls.brief.pk])

    def data(self, **changes):
        values = {
            name: getattr(self.brief, name)
            for name in (
                "title",
                "campaign_date",
                "programme",
                "lesson_details",
                "lesson_schedule",
                "price_or_offer",
                "registration_url",
                "audience",
                "grade",
                "short_sms_pitch",
                "video_cycle",
            )
        }
        return values | {"_continue": "1"} | changes

    def review(self, pk):
        return self.client.post(
            self.list_url, {"action": "mark_reviewed", "_selected_action": str(pk), "index": "0"}, follow=True
        )

    def test_save_preview_review_and_edited_brief_requires_new_review(self):
        self.client.force_login(self.admin)
        self.assertContains(self.client.get(self.list_url), self.brief.title)
        self.assertContains(self.client.get(self.add_url), "Private review only")
        self.assertContains(self.client.post(self.add_url, self.data(), follow=True), "R100 per hour")
        created = CampaignBrief.objects.exclude(pk=self.brief.pk).get()
        preview = self.client.get(reverse("admin:marketing_campaignbrief_change", args=[created.pk]))
        self.assertContains(preview, "116/160 characters")
        self.assertContains(preview, "Reply STOP to opt out.")
        self.assertContains(preview, "No storyboard for this cycle.")
        self.assertContains(preview, "2027-01-10")
        self.assertContains(self.review(created.pk), "marked reviewed")
        created.refresh_from_db()
        self.assertIsNotNone(created.reviewed_at)
        change_url = reverse("admin:marketing_campaignbrief_change", args=[created.pk])
        self.client.post(change_url, self.data(price_or_offer="R260"), follow=True)
        created.refresh_from_db()
        self.assertIsNone(created.reviewed_at)

    def test_missing_details_can_be_saved_but_not_marked_reviewed(self):
        self.client.force_login(self.admin)
        self.client.post(self.change_url, self.data(registration_url="", grade=""), follow=True)
        page = self.client.get(self.change_url)
        self.assertContains(page, "Please confirm: Register link, grade.")
        self.assertContains(page, "[PLACEHOLDER]")
        self.assertContains(self.review(self.brief.pk), "still need details or edits")
        self.brief.refresh_from_db()
        self.assertIsNone(self.brief.reviewed_at)

    def test_link_validation_and_overlong_drafts(self):
        self.client.force_login(self.admin)
        page = self.client.post(self.change_url, self.data(registration_url="http://example.com/register"))
        self.assertContains(page, "Enter a valid URL")
        self.client.post(self.change_url, self.data(short_sms_pitch="a" * 100))
        page = self.client.get(self.change_url)
        self.assertContains(page, "160 characters max")
        self.assertContains(self.review(self.brief.pk), "still need details or edits")

    def test_storyboard_opt_in_and_safe_display(self):
        self.client.force_login(self.admin)
        response = self.client.post(
            self.change_url, self.data(video_cycle="yes", lesson_details="<script>alert(123)</script>"), follow=True
        )
        self.assertContains(response, "0–3 s")
        self.assertContains(response, "38–50 s")
        self.assertContains(response, "On-screen text / captions")
        self.assertContains(response, "&lt;script&gt;alert(123)&lt;/script&gt;")
        self.assertNotContains(response, "<script>alert(123)</script>")

    def test_private_access_and_no_public_export(self):
        self.assertEqual(self.client.get(self.list_url).status_code, 302)
        self.client.force_login(self.staff)
        for url in (self.list_url, self.add_url, self.change_url):
            self.assertEqual(self.client.get(url).status_code, 403)
            self.assertEqual(self.client.post(url, self.data()).status_code, 403)
        self.client.logout()
        self.assertEqual(self.client.get("/api/v1/marketing/campaignbrief/").status_code, 404)

    def test_example_uses_brief_facts_and_no_video(self):
        draft = generate(self.brief)
        self.assertTrue(draft.reviewable)
        self.assertIn("R100 per hour", draft.announcement)
        self.assertIn("24/7", draft.announcement)
        self.assertEqual(draft.storyboard, ())
        self.assertEqual(draft.sms_length, 116)
        self.assertEqual(draft.next_brief_date, date(2027, 1, 10))
