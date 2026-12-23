"""Count or copy legacy request uploads without removing their old copies."""

import hashlib

from django.conf import settings
from django.core.files.base import ContentFile
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from content.models import VideoRequestDocument
from content.services.video_requests import AWS_DOCUMENT_PREFIX, video_request_document_storage

MAX_BATCH = 100
MAX_FILE = 15 * 1024 * 1024


def verified_bytes(storage, key, record):
    if not 0 < record.size_bytes <= MAX_FILE:
        raise CommandError("Unexpected legacy attachment size. No pointer was changed for this record.")
    with storage.open(key, "rb") as file:
        data = file.read(record.size_bytes + 1)
    if len(data) != record.size_bytes or hashlib.sha256(data).hexdigest() != record.sha256:
        raise CommandError("An attachment failed its integrity check. No pointer was changed for this record.")
    return data


class Command(BaseCommand):
    help = "Count legacy student video-request uploads, or copy a bounded batch into private AWS S3."

    def add_arguments(self, parser):
        parser.add_argument("--apply", action="store_true")
        parser.add_argument("--limit", type=int, default=20)

    def handle(self, *args, **options):
        legacy = VideoRequestDocument.objects.exclude(storage_path__startswith=AWS_DOCUMENT_PREFIX)
        self.stdout.write(f"Legacy student request uploads: {legacy.count()}")
        if not options["apply"]:
            return
        if not settings.AMARIS_VIDEO_REQUEST_DOCUMENTS_AWS:
            raise CommandError("Verify and enable the private AWS attachment store first.")
        limit = options["limit"]
        if not 1 <= limit <= MAX_BATCH:
            raise CommandError("Limit must be between 1 and 100 attachments per batch.")
        destination = video_request_document_storage(AWS_DOCUMENT_PREFIX)
        copied = 0
        for pk in legacy.order_by("pk").values_list("pk", flat=True)[:limit]:
            with transaction.atomic():
                row = VideoRequestDocument.objects.select_for_update().get(pk=pk)
                old = row.storage_path
                if old.startswith(AWS_DOCUMENT_PREFIX):
                    continue
                new = AWS_DOCUMENT_PREFIX + old
                if len(new) > 512 or not old.startswith(str(row.request.student.supabase_user_id) + "/video-requests/"):
                    raise CommandError("Unexpected legacy attachment path. No pointer was changed for this record.")
                payload = verified_bytes(video_request_document_storage(old), old, row)
                if not destination.exists(new):
                    actual = destination.save(new, ContentFile(payload))
                    if actual != new:
                        raise CommandError("AWS did not preserve the expected private key.")
                verified_bytes(destination, new, row)
                row.storage_path = new
                row.save(update_fields=("storage_path",))
                copied += 1
        self.stdout.write(f"Copied and verified: {copied}. Legacy copies were retained.")
