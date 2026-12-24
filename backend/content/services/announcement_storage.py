"""Private storage for AnnouncementMedia only; never retarget the default storage."""

from pathlib import PurePosixPath
from typing import Any
from urllib.parse import urlsplit
from uuid import uuid4

import boto3
from botocore.config import Config
from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
from django.core.files.storage import Storage, default_storage, storages
from django.utils.deconstruct import deconstructible

from .direct_uploads import DirectUploadedFile, is_direct

PREFIX = "marketing/announcements/aws-v1/"
TYPES = {
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
    ".webp": "image/webp",
    ".webm": "video/webm",
    ".mp4": "video/mp4",
    ".pdf": "application/pdf",
}


def aws_ready():
    return bool(
        settings.ANNOUNCEMENT_AWS_STORAGE_ENABLED
        and settings.ACADEMY_MEDIA_BUCKET
        and settings.ACADEMY_MEDIA_REGION
        and "academy_media" in settings.STORAGES
    )


def legacy_ready():
    default: Any = settings.STORAGES.get("default", {})
    return bool(
        getattr(settings, "SUPABASE_S3_ADMIN_BUCKET", "")
        and getattr(settings, "SUPABASE_S3_ENDPOINT_URL", "")
        and default.get("BACKEND") == "amaris_cms.storage.SupabaseS3Storage"
    )


def upload_ready():
    if settings.ANNOUNCEMENT_AWS_STORAGE_ENABLED:
        return aws_ready()
    return legacy_ready()


def on_aws(name):
    return name.startswith(PREFIX) or is_direct(name)


def readable(name):
    return bool(name) and (aws_ready() if on_aws(name) else legacy_ready())


def new_key(name):
    suffix = PurePosixPath(name).suffix.lower()
    return f"{PREFIX}{uuid4().hex}{suffix}"


def _client():
    return boto3.client(
        "s3",
        endpoint_url=f"https://s3.{settings.ACADEMY_MEDIA_REGION}.amazonaws.com",
        region_name=settings.ACADEMY_MEDIA_REGION,
        config=Config(signature_version="s3v4", s3={"addressing_style": "virtual"}),
    )


def _check_host(url, aws):
    parsed = urlsplit(url)
    host = (
        f"{settings.ACADEMY_MEDIA_BUCKET}.s3.{settings.ACADEMY_MEDIA_REGION}.amazonaws.com"
        if aws
        else urlsplit(settings.SUPABASE_S3_ENDPOINT_URL).netloc
    )
    if parsed.scheme != "https" or not host or parsed.netloc != host or not parsed.query or parsed.fragment:
        raise ImproperlyConfigured("Invalid private announcement media URL.")
    return url


@deconstructible
class AnnouncementMediaStorage(Storage):
    def save(self, name, content, max_length=None):
        if isinstance(content, DirectUploadedFile):
            return content.claim()
        if not settings.ANNOUNCEMENT_AWS_STORAGE_ENABLED:
            if not legacy_ready():
                raise ImproperlyConfigured("Private announcement storage is not configured.")
            return default_storage.save(name, content, max_length=max_length)
        if not aws_ready():
            raise ImproperlyConfigured("Private AWS announcement storage is not configured.")
        suffix = PurePosixPath(name).suffix.lower()
        key = new_key(name)
        if suffix not in TYPES or not key.startswith(PREFIX) or (max_length and len(key) > max_length):
            raise ValueError("Invalid announcement file name.")
        if content.size > 1024**3:
            raise ValueError("Announcement uploads are capped at 1 GB.")
        content.seek(0)
        # Conditional PUT needs only PutObject. A HEAD for a missing key can return 403
        # when the task role deliberately has no ListBucket permission.
        _client().put_object(
            Bucket=settings.ACADEMY_MEDIA_BUCKET,
            Key=key,
            Body=content.file,
            ContentLength=content.size,
            ContentType=TYPES[suffix],
            IfNoneMatch="*",
            ServerSideEncryption="AES256",
            CacheControl="private, no-store",
        )
        return key

    def _open(self, name, mode="rb"):
        if not readable(name):
            raise FileNotFoundError(name)
        backend = storages["academy_media"] if on_aws(name) else default_storage
        return backend.open(name, mode)

    def url(self, name, expire=120):
        if not readable(name):
            raise ImproperlyConfigured("Private announcement storage is not configured.")
        seconds = max(1, min(int(expire), 120))
        if on_aws(name):
            url = _client().generate_presigned_url(
                "get_object",
                Params={"Bucket": settings.ACADEMY_MEDIA_BUCKET, "Key": name},
                ExpiresIn=seconds,
            )
            return _check_host(url, aws=True)
        # The configured S3 backend accepts an expiry; Django's base Storage does not declare it.
        backend: Any = default_storage
        return _check_host(backend.url(name, expire=seconds), aws=False)


announcement_files = AnnouncementMediaStorage()
