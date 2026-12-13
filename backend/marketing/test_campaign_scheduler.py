import hashlib
from datetime import date, datetime
from io import BytesIO
from types import SimpleNamespace
from unittest.mock import Mock, patch

from django.core.management import CommandError, call_command
from django.test import TestCase, override_settings
from django.urls import reverse

from content.models import Announcement, AnnouncementMedia
from marketing import campaign_video
from marketing.management.commands.stage_marketing_campaign import REGISTER, SAST, stage, upcoming_slot
from marketing.models import CampaignBrief, StagedCampaign

DUE = datetime(2026, 12, 27, 9, 0, tzinfo=SAST)
NOW = datetime(2026, 12, 23, 9, 0, tzinfo=SAST)
TASK_PATH = "marketing.management.commands.stage_marketing_campaign"


@override_settings(ACADEMY_MEDIA_BUCKET="isolated-staging-fixture")
class CampaignSchedulerTests(TestCase):
    def setUp(self):
        self.brief = CampaignBrief.objects.create(
            title="One maths topic at a time",
            campaign_date=DUE.date(),
            programme="One-to-one maths",
            lesson_details="Work through one topic with an Amaris tutor.",
            lesson_schedule="Daily, subject to tutor availability",
            price_or_offer="R250 per hour",
            registration_url=REGISTER,
            audience="parents",
            grade="Grade 12 CAPS",
            video_cycle="yes",
            allow_staging_schedule=True,
            reviewed_at=NOW,
        )
        self.s3 = Mock()
        self.storage = SimpleNamespace(PREFIX="marketing/announcements/aws-v1/", _client=lambda: self.s3)

    def test_cadence_and_no_backfill(self):
        anchor = date(2026, 12, 27)
        self.assertIsNone(upcoming_slot(datetime(2026, 12, 19, 9, tzinfo=SAST), anchor))
        self.assertEqual(upcoming_slot(NOW, anchor), DUE)
        self.assertIsNone(upcoming_slot(DUE, anchor))
        self.assertEqual(upcoming_slot(datetime(2027, 1, 4, 9, tzinfo=SAST), anchor).day, 10)
        self.assertEqual(upcoming_slot(datetime(2027, 1, 20, 9, tzinfo=SAST), anchor).day, 24)

    def test_command_rejects_non_ecs(self):
        with patch.dict("os.environ", {}, clear=True), self.assertRaises(CommandError):
            call_command("stage_marketing_campaign")

    def test_unreviewed_and_unselected_briefs_do_not_write(self):
        self.brief.allow_staging_schedule = False
        self.brief.save()
        self.assertEqual(stage(DUE, self.storage), "no reviewed brief")
        self.brief.allow_staging_schedule, self.brief.reviewed_at = True, None
        self.brief.save()
        self.assertEqual(stage(DUE, self.storage), "no reviewed brief")
        self.s3.put_object.assert_not_called()

    def test_real_video_to_s3_to_scheduled_feed(self):
        original_render = campaign_video.render
        saved = {}

        def render(storyboard):
            data = original_render(storyboard)
            self.assertEqual(data[4:8], b"ftyp")
            saved["body"] = data
            return data

        def read_object(**kwargs):
            data = saved["body"]
            return {"Body": BytesIO(data), "ContentLength": len(data),
                    "ContentType": "video/mp4", "ServerSideEncryption": "AES256"}

        self.s3.get_object.side_effect = read_object
        with patch(f"{TASK_PATH}.timezone.now", return_value=NOW), patch.object(campaign_video, "render", side_effect=render):
            self.assertEqual(stage(DUE, self.storage), "scheduled for staging")
            self.assertEqual(stage(DUE, self.storage), "already scheduled")

        notice = StagedCampaign.objects.get().announcement
        media = notice.media.get()
        put = self.s3.put_object.call_args.kwargs
        self.assertEqual(put["Key"], media.file.name)
        self.assertIn(hashlib.sha256(saved["body"]).hexdigest(), media.file.name)
        self.assertEqual((put["IfNoneMatch"], put["ServerSideEncryption"]), ("*", "AES256"))
        self.assertNotIn("ACL", put)
        self.assertEqual(self.s3.put_object.call_count, 1)

        media_url = reverse("public-marketing-media", args=[media.pk])
        with patch("content.views.timezone.now", return_value=NOW):
            self.assertNotContains(self.client.get("/api/v1/announcements/", secure=True), notice.title)
            self.assertEqual(self.client.get(media_url, secure=True).status_code, 404)
        with patch("content.views.timezone.now", return_value=DUE):
            self.assertContains(self.client.get("/api/v1/announcements/", secure=True), notice.title)
        with patch("content.views.timezone.now", return_value=notice.expires_at):
            self.assertNotContains(self.client.get("/api/v1/announcements/", secure=True), notice.title)
            self.assertEqual(self.client.get(media_url, secure=True).status_code, 404)

    def test_bad_object_never_creates_a_notice(self):
        self.s3.get_object.return_value = {"Body": BytesIO(b"bad"), "ContentLength": 3,
                                          "ContentType": "video/mp4", "ServerSideEncryption": "AES256"}
        with patch.object(campaign_video, "render", return_value=b"the rendered data"), self.assertRaises(CommandError):
            stage(DUE, self.storage)
        self.assertFalse(Announcement.objects.exists())
        self.assertFalse(StagedCampaign.objects.exists())

    def test_text_only_does_not_upload(self):
        self.brief.video_cycle = "no"
        self.brief.save()
        with patch(f"{TASK_PATH}.timezone.now", return_value=NOW):
            self.assertEqual(stage(DUE, self.storage), "scheduled for staging")
        self.s3.put_object.assert_not_called()
        self.assertFalse(AnnouncementMedia.objects.exists())

    def test_reusable_approved_facts_rotate_without_a_new_brief(self):
        anchor = DUE.date()
        self.brief.campaign_date = date(2026, 12, 13)
        self.brief.reuse_until = date(2027, 1, 24)
        self.brief.video_cycle = "no"
        self.brief.save()
        again = datetime(2027, 1, 10, 9, tzinfo=SAST)
        with patch(f"{TASK_PATH}.timezone.now", return_value=NOW):
            self.assertEqual(stage(DUE, self.storage, self.brief.pk, anchor), "scheduled for staging")
            self.assertEqual(stage(again, self.storage, self.brief.pk, anchor), "scheduled for staging")
            past_approval = datetime(2027, 1, 24, 9, tzinfo=SAST)
            self.assertEqual(stage(past_approval, self.storage, self.brief.pk, anchor), "no reviewed brief")
        first, second = Announcement.objects.order_by("publish_at")
        self.assertNotEqual(first.title, second.title)
        self.assertNotEqual(first.message, second.message)
        for notice in (first, second):
            self.assertIn("R250 per hour", notice.message)
            self.assertEqual(notice.link_url, REGISTER)
