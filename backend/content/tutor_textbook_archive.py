"""Read-only access to the verified Siyavula learner archive; enabled only for the known staging media bucket."""

import base64
import json
from functools import lru_cache
from pathlib import Path
from uuid import NAMESPACE_URL, uuid5

import boto3
from botocore.config import Config
from django.conf import settings
from django.utils.http import content_disposition_header

ACCOUNT_ID = "110156539003"
REGION = "eu-north-1"
BUCKET = f"amaris-mathematics-academy-media-stage-{ACCOUNT_ID}-{REGION}"
PREFIX = "curriculum/reviewed-siyavula/v1"
MANIFEST = Path(__file__).with_name("tutor_textbook_archive.json")


def enabled():
    return settings.ACADEMY_MEDIA_BUCKET == BUCKET and settings.ACADEMY_MEDIA_REGION == REGION


def archive_key(book):
    return (
        f'{PREFIX}/caps/grade-{book["grade"]}/{book["subject"]}/{book["language"]}/'
        f'{book["slug"]}-{book["sha256"][:16]}.{book["format"]}'
    )


@lru_cache(maxsize=1)
def books():
    return {
        uuid5(NAMESPACE_URL, f"s3://{BUCKET}/{archive_key(book)}"): book
        for book in json.loads(MANIFEST.read_text(encoding="utf-8"))
    }


def summaries():
    if not enabled():
        return []
    return [
        {key: book[key] for key in ("title", "grade", "language", "format", "license", "license_url", "bytes")}
        | {"id": str(resource_id)}
        for resource_id, book in books().items()
    ]


@lru_cache(maxsize=1)
def s3():
    # Resolve short-lived infrastructure credentials; no keys are passed to the application.
    return boto3.client(
        "s3",
        region_name=REGION,
        config=Config(
            signature_version="s3v4",
            connect_timeout=3,
            read_timeout=3,
            retries={"mode": "standard", "total_max_attempts": 2},
            s3={"addressing_style": "virtual"},
        ),
    )


def signed_book_url(book, *, inline):
    key = archive_key(book)
    media = "application/pdf" if book["format"] == "pdf" else "application/epub+zip"
    client = s3()
    checksum = base64.b64encode(bytes.fromhex(book["sha256"])).decode("ascii")
    head = client.head_object(Bucket=BUCKET, Key=key, ExpectedBucketOwner=ACCOUNT_ID, ChecksumMode="ENABLED")
    if (
        head.get("ChecksumSHA256") != checksum
        or head.get("ContentLength") != book["bytes"]
        or head.get("ContentType") != media
    ):
        raise ValueError("The private textbook does not match the verified archive.")
    return client.generate_presigned_url(
        "get_object",
        Params={
            "Bucket": BUCKET,
            "Key": key,
            "ResponseContentDisposition": content_disposition_header(not inline, f'{book["slug"]}.{book["format"]}'),
            "ResponseContentType": media,
            "ResponseCacheControl": "private, no-store",
        },
        ExpiresIn=300,
        HttpMethod="GET",
    )
