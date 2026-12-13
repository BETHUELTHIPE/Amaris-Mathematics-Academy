"""Test the real staging task, private S3 and Django publication gates."""
import hashlib
import re
from datetime import timedelta
from unittest.mock import patch
from urllib.request import Request, urlopen

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.http import Http404
from django.test import RequestFactory
from django.utils import timezone

from content.models import Announcement, AnnouncementMedia
from content.views import AnnouncementViewSet, public_marketing_media
from marketing.campaign_video import render
from marketing.management.commands.stage_marketing_campaign import _checked_storage, _upload


class Command(BaseCommand):
    help = "Run a disposable, never-public campaign verification on AWS staging."

    def add_arguments(self, parser):
        parser.add_argument("--run-id", required=True)

    def handle(self, *args, **options):
        storage = _checked_storage()
        run_id = options["run_id"]
        if not re.fullmatch(r"[1-9][0-9]{0,19}-[1-9][0-9]{0,5}", run_id):
            raise CommandError("Canary run ID must be the CI run and attempt.")
        identifier = hashlib.sha256(f"amaris-staging-campaign-e2e:{run_id}".encode()).hexdigest()[:32]
        key = f"{storage.PREFIX}{identifier}.mp4"
        scenes = (
            ("", "", "Stuck on a question?", ""),
            ("", "", "A staging test checks that a maths campaign can play correctly.", ""),
            ("", "", "This video is only a staging test. It is not an offer.", ""),
            ("", "", "", ""),
        )
        body = render(scenes)
        _upload(storage, body, key)
        due = timezone.now() + timedelta(minutes=30)
        request = RequestFactory().get("/", secure=True)
        with transaction.atomic():
            item = Announcement.objects.create(
                title=f"STAGING ONLY campaign video QA {identifier}",
                message="Disposable verification; never committed to the Announcements page.",
                is_published=True,
                publish_at=due,
                expires_at=due + timedelta(days=14),
            )
            media = AnnouncementMedia.objects.create(
                announcement=item, file=key, kind=AnnouncementMedia.Kind.VIDEO, title=item.title,
            )
            with patch("content.views.timezone.now", return_value=due - timedelta(seconds=1)):
                if AnnouncementViewSet().get_queryset().filter(pk=item.pk).exists():
                    raise CommandError("Scheduled campaign was visible early.")
                try:
                    public_marketing_media(request, media.pk)
                except Http404:
                    pass
                else:
                    raise CommandError("Scheduled video was accessible early.")
            with patch("content.views.timezone.now", return_value=due):
                if not AnnouncementViewSet().get_queryset().filter(pk=item.pk).exists():
                    raise CommandError("Scheduled campaign was not eligible at publication.")
                reply = public_marketing_media(request, media.pk)
                if reply.status_code != 302 or "X-Amz-Signature=" not in reply["Location"]:
                    raise CommandError("Published campaign did not return a private signed playback URL.")
                with urlopen(Request(reply["Location"], headers={"Range": "bytes=0-63"}), timeout=10) as response:
                    if response.status != 206 or response.read(65) != body[:64]:
                        raise CommandError("Signed playback range did not match the uploaded MP4.")
            transaction.set_rollback(True)
        if Announcement.objects.filter(title=f"STAGING ONLY campaign video QA {identifier}").exists():
            raise CommandError("Canary announcement was not rolled back.")
        self.stdout.write("STAGING_CAMPAIGN_ECS_RENDER_S3_RANGE_AND_DJANGO_GATE_PASS")
