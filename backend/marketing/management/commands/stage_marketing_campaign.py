"""Prepare one reviewed campaign for the next fortnightly slot."""

import base64
import hashlib
import os
import re
import json
from dataclasses import replace
from datetime import date, datetime, time, timedelta
from urllib.request import urlopen
from zoneinfo import ZoneInfo

from botocore.exceptions import ClientError
from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import connection, transaction
from django.utils import timezone

from content.models import Announcement, AnnouncementMedia
from marketing import campaign_video
from marketing.drafts import generate
from marketing.models import CampaignBrief, StagedCampaign

SAST = ZoneInfo("Africa/Johannesburg")
CADENCE = 14
LEAD = 7
REGISTER = "https://amaris-mathematics-academy.bethuelthipe.chatgpt.site/register"


def upcoming_slot(now, anchor):
    local = now.astimezone(SAST)
    days = (local.date() - anchor).days
    number = max(0, days // CADENCE)
    slot = datetime.combine(anchor + timedelta(days=CADENCE * number), time(9), SAST)
    if local >= slot:
        slot += timedelta(days=CADENCE)
    return slot if slot - local <= timedelta(days=LEAD) else None


def _checked_storage():
    if os.getenv("AMARIS_CAMPAIGN_TARGET") != "aws-ecs-staging":
        raise CommandError("Fortnightly campaigns are disabled outside the dedicated staging task.")
    uri = os.getenv("ECS_CONTAINER_METADATA_URI_V4", "")
    if not re.fullmatch(r"http://169\.254\.170\.2/v4/[0-9a-f-]+", uri):
        raise CommandError("A staging ECS task metadata URI is required.")
    try:
        with urlopen(f"{uri}/task", timeout=2) as response:
            metadata = json.loads(response.read(256 * 1024))
    except (OSError, ValueError) as error:
        raise CommandError("Cannot verify ECS staging task metadata.") from error
    cluster = metadata.get("Cluster", "").rsplit("/", 1)[-1]
    if cluster != "amaris-ecs-staging" or metadata.get("Family") != "amaris-staging-campaign":
        raise CommandError("Only the dedicated Amaris staging campaign task can schedule campaigns.")
    from content.services import announcement_storage as storage

    approved_bucket = os.getenv("AMARIS_CAMPAIGN_STAGING_BUCKET", "")
    project = os.getenv("AMARIS_CAMPAIGN_STAGING_DB_PROJECT", "")
    database = settings.DATABASES["default"]
    host, user = database.get("HOST", ""), database.get("USER", "")
    approved_db = project == "atyhhjwwxgzeurnwayay" and (
        host == f"db.{project}.supabase.co" or (host.endswith(".pooler.supabase.com") and user.endswith(f".{project}"))
    )
    if not (approved_bucket and approved_bucket == settings.ACADEMY_MEDIA_BUCKET
            and settings.ACADEMY_MEDIA_REGION == "eu-north-1" and storage.aws_ready()
            and approved_db
            and database.get("ENGINE") == "django.db.backends.postgresql"):
        raise CommandError("Staging PostgreSQL and private S3 must match the dedicated task configuration.")
    return storage


def _upload(storage, body, key):
    client = storage._client()
    bucket = settings.ACADEMY_MEDIA_BUCKET
    checksum = base64.b64encode(hashlib.sha256(body).digest()).decode()
    try:
        client.put_object(
            Bucket=bucket, Key=key, Body=body, ContentLength=len(body), ContentType="video/mp4",
            ChecksumSHA256=checksum, IfNoneMatch="*", ServerSideEncryption="AES256",
            CacheControl="private, no-store",
        )
    except ClientError as error:
        if error.response["ResponseMetadata"]["HTTPStatusCode"] != 412:
            raise
    uploaded = client.get_object(Bucket=bucket, Key=key)
    with uploaded["Body"] as stream:
        verified = hashlib.sha256(stream.read(len(body) + 1)).digest()
    if (uploaded["ContentLength"] != len(body)
            or uploaded["ContentType"] != "video/mp4"
            or uploaded["ServerSideEncryption"] != "AES256"
            or base64.b64encode(verified).decode() != checksum):
        raise CommandError("Private S3 readback did not match the rendered video.")


THEMES = (
    ("Start with one topic", "Which topic comes first?"),
    ("Make space for maths practice", "Ready to practise maths?"),
    ("Work through a tricky question", "Stuck on a question?"),
    ("Make a plan for revision", "What comes next in revision?"),
    ("Ask a maths question", "What would you ask?"),
    ("Build a steady study routine", "Time for a fresh start?"),
)


def _eligible_briefs(day, reusable_id):
    brief_query = CampaignBrief.objects.filter(reviewed_at__isnull=False, allow_staging_schedule=True)
    dated = list(brief_query.filter(campaign_date=day)[:2])
    if dated or reusable_id is None:
        return dated, False
    # Facts must remain approved for the complete display window.
    return list(brief_query.filter(pk=reusable_id, campaign_date__lt=day,
                                   reuse_until__gte=day + timedelta(days=CADENCE))[:1]), True


def _campaign(brief, reused, slot, anchor):
    draft = generate(brief)
    if not draft.reviewable or brief.registration_url != REGISTER:
        raise CommandError("The approved brief is incomplete or does not use the verified Register URL.")
    if not reused:
        return brief.title, draft
    number = (slot.date() - anchor).days // CADENCE
    title, hook = THEMES[number % len(THEMES)]
    announcement = f"{hook}\n\n{draft.announcement}"
    if len(announcement.split()) > 120:
        raise CommandError("The reused brief exceeds the campaign word limit.")
    storyboard = draft.storyboard
    if storyboard:
        timing, visual, _, _ = storyboard[0]
        storyboard = ((timing, visual, hook, hook), *storyboard[1:])
    return title, replace(draft, announcement=announcement, storyboard=storyboard)


def stage(slot, storage, reusable_id=None, anchor=None):
    day = slot.date()
    if StagedCampaign.objects.filter(slot=day).exists():
        return "already scheduled"
    briefs, reused = _eligible_briefs(day, reusable_id)
    if not briefs:
        return "no reviewed brief"
    if len(briefs) != 1:
        raise CommandError("More than one reviewed brief for this cycle; no post scheduled.")
    brief = briefs[0]
    title, draft = _campaign(brief, reused, slot, anchor or day)
    digest = hashlib.sha256(draft.announcement.encode()).hexdigest()
    key = ""
    if draft.storyboard:
        body = campaign_video.render(draft.storyboard)
        # A content-addressed key lets failed or retried jobs safely reuse the same bytes.
        key = f"{storage.PREFIX}{hashlib.sha256(body).hexdigest()}.mp4"
        _upload(storage, body, key)
    with transaction.atomic():
        if connection.vendor == "postgresql":
            with connection.cursor() as cursor:
                cursor.execute("SELECT pg_advisory_xact_lock(%s, %s)", [28117191, day.toordinal()])
        locked, still_reused = _eligible_briefs(day, reusable_id)
        if StagedCampaign.objects.filter(slot=day).exists():
            return "already scheduled"
        if (len(locked) != 1 or locked[0].pk != brief.pk or locked[0].reviewed_at != brief.reviewed_at
                or locked[0].updated_at != brief.updated_at or reused != still_reused
                or _campaign(locked[0], still_reused, slot, anchor or day) != (title, draft)):
            raise CommandError("The reviewed brief changed while the campaign was prepared.")
        if timezone.now() >= slot:
            raise CommandError("Publication window elapsed; no late post scheduled.")
        notice = Announcement(title=title, message=draft.announcement, link_url=REGISTER,
                              link_label="Register", is_published=True, publish_at=slot,
                              expires_at=slot + timedelta(days=CADENCE))
        notice.full_clean()
        notice.save()
        if key:
            media = AnnouncementMedia(announcement=notice, title=notice.title,
                                      kind=AnnouncementMedia.Kind.VIDEO, file=key)
            media.full_clean()
            media.save()
        StagedCampaign.objects.create(slot=day, brief=brief, announcement=notice, copy_digest=digest)
    return "scheduled for staging"


class Command(BaseCommand):
    help = "Generate, verify and schedule an approved campaign on staging only."

    def handle(self, *args, **options):
        storage = _checked_storage()
        try:
            anchor = date.fromisoformat(os.environ["AMARIS_CAMPAIGN_ANCHOR_DATE"])
        except (KeyError, ValueError) as error:
            raise CommandError("Set the approved staging cadence anchor date.") from error
        slot = upcoming_slot(timezone.now(), anchor)
        if slot is None:
            self.stdout.write("No upcoming fortnightly campaign in the preparation window.")
            return
        reusable = os.getenv("AMARIS_CAMPAIGN_REUSABLE_BRIEF_ID")
        if reusable is not None and not re.fullmatch(r"[1-9][0-9]{0,17}", reusable):
            raise CommandError("The reusable brief ID must be a positive integer.")
        result = stage(slot, storage, reusable_id=int(reusable) if reusable else None, anchor=anchor)
        self.stdout.write(f"{slot.date().isoformat()}: {result}")
