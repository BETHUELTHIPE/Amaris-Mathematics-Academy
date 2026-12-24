"""AWS-primary, Supabase-secondary homework replication with a durable database queue."""

import hashlib
import logging
from datetime import timedelta

from botocore.exceptions import BotoCoreError, ClientError
from django.core.files.base import ContentFile
from django.core.files.storage import storages
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from content.services.direct_uploads import PREFIX as DIRECT_PREFIX
from content.tutor_academic_models import TutorAcademicRecord

logger = logging.getLogger(__name__)
MAX_BYTES = 10 * 1024 * 1024
STORAGE_ERRORS = (OSError, BotoCoreError, ClientError, ValueError)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def read_bounded(storage, key):
    with storage.open(key, "rb") as file:
        data = file.read(MAX_BYTES + 1)
    if not 0 < len(data) <= MAX_BYTES:
        raise OSError("Invalid homework file length.")
    return data


def read_verified(storage, key, expected):
    data = read_bounded(storage, key)
    if not expected or digest(data) != expected:
        raise OSError("Homework integrity verification failed.")
    return data


def copy_verified(storage, key, data, expected):
    if digest(data) != expected:
        raise OSError("Source homework integrity verification failed.")
    if not storage.exists(key):
        saved = storage.save(key, ContentFile(data))
        if saved != key:
            # Never mark a differently named object as the verified backup.
            storage.delete(saved)
            raise OSError("Homework object key changed.")
    # If an object already exists, do not overwrite it; confirm exact bytes.
    read_verified(storage, key, expected)


def pending_homework(now):
    return (
        TutorAcademicRecord.objects.exclude(homework_file="")
        .filter(
            homework_backup_at__isnull=True,
        )
        # Sent straight to the versioned AWS bucket, and larger than Supabase accepts.
        .exclude(homework_file__startswith=DIRECT_PREFIX)
        .filter(Q(homework_backup_retry_at__isnull=True) | Q(homework_backup_retry_at__lte=now))
    )


def replicate_one(pk):
    # Lock a single record, not the entire queue. The upload endpoint locks the
    # booking before editing the same record, and this job never changes marks.
    with transaction.atomic():
        now = timezone.now()
        record = pending_homework(now).select_for_update(skip_locked=True).filter(pk=pk).first()
        if record is None:
            return False
        key = record.homework_file.name
        primary = record.homework_file.storage
        secondary = storages["homework_secondary"]
        try:
            if record.homework_primary_at is None:
                # Pre-cutover records already exist in Supabase. Promote a
                # verified copy to AWS before changing their primary marker.
                data = read_bounded(secondary, key)
                expected = digest(data)
                if record.homework_sha256 and record.homework_sha256 != expected:
                    raise OSError("Legacy homework integrity mismatch.")
                copy_verified(primary, key, data, expected)
                record.homework_sha256 = expected
                record.homework_primary_at = now
            else:
                expected = record.homework_sha256
                data = read_verified(primary, key, expected)
            copy_verified(secondary, key, data, expected)
        except STORAGE_ERRORS:
            record.homework_backup_attempts += 1
            delay = min(3600, 60 * 2 ** min(record.homework_backup_attempts, 6))
            record.homework_backup_retry_at = now + timedelta(seconds=delay)
            record.save(update_fields=["homework_backup_attempts", "homework_backup_retry_at"])
            # Do not log file names, URLs, credentials, or document content.
            logger.warning("Homework replication failed; durable retry scheduled. record=%s", record.pk)
            return False
        record.homework_backup_at = now
        record.homework_backup_retry_at = None
        record.save(
            update_fields=[
                "homework_sha256",
                "homework_primary_at",
                "homework_backup_at",
                "homework_backup_retry_at",
            ]
        )
        return True


def homework_download(record):
    key = record.homework_file.name
    if record.homework_primary_at is None:
        # Legacy uploads predate this cutover. Preserve access until promotion.
        return ContentFile(read_bounded(storages["homework_secondary"], key))
    try:
        return ContentFile(read_verified(record.homework_file.storage, key, record.homework_sha256))
    except STORAGE_ERRORS:
        if record.homework_backup_at is None:
            raise
        # Secondary reads are allowed only for an independently verified copy.
        return ContentFile(read_verified(storages["homework_secondary"], key, record.homework_sha256))
