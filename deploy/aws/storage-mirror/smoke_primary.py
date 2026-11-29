"""Verify the real Django AWS primary path and Supabase recovery with synthetic files."""

import json
from contextlib import closing
from urllib.error import HTTPError
from urllib.parse import urlsplit, urlunsplit
from urllib.request import urlopen
from uuid import uuid4

import boto3
import django
from amaris_cms.storage import AWS_STORAGE_BUCKETS, aws_file_storages
from django.conf import settings
from django.core.files.base import ContentFile
from django.core.files.storage import storages

from mirror import recover_to_supabase, source_client

ACCOUNT = "110156539003"
PROJECT = "atyhhjwwxgzeurnwayay"
BUCKET = AWS_STORAGE_BUCKETS[PROJECT]
ROLES = (
    ("student_private", "students", "amaris-staging-students"),
    ("tutor_qualifications", "tutors", "amaris-tutor-files"),
    ("default", "django-admin", "amaris-staging-admin"),
)


def check(role, aws, secondary, nonce):
    alias, folder, secondary_bucket = role
    storage = storages[alias]
    name = f"staging-primary-smoke/{nonce}/document.txt"
    aws_key = f"{folder}/{name}"
    try:
        original = b"synthetic AWS primary file"
        expected = b"updated synthetic AWS primary file"
        assert storage.save(name, ContentFile(original)) == name
        current = aws.head_object(
            Bucket=BUCKET, Key=aws_key, ExpectedBucketOwner=ACCOUNT
        )
        original_version = current["VersionId"]
        assert original_version != "null"
        with storage.open(name, "rb") as from_django:
            assert from_django.read() == original
        url = storage.url(name, expire=90)
        parsed = urlsplit(url)
        assert parsed.hostname == f"{BUCKET}.s3.eu-north-1.amazonaws.com"
        with urlopen(url, timeout=15) as signed:
            assert signed.read() == original
        try:
            with urlopen(urlunsplit(parsed._replace(query="")), timeout=15):
                raise AssertionError(
                    "The anonymous AWS download unexpectedly succeeded."
                )
        except HTTPError as exc:
            assert exc.code == 403

        def sync_file(snapshot, previous):
            item = {
                "Key": aws_key,
                "ETag": snapshot["ETag"],
                "Size": snapshot["ContentLength"],
            }
            return recover_to_supabase(
                aws, BUCKET, secondary, secondary_bucket, item, folder, previous
            )

        first, copied = sync_file(current, {})
        assert copied and first["version_id"] == original_version
        if folder == "students":
            # Student storage deliberately overwrites the original logical key.
            assert storage.save(name, ContentFile(expected)) == name
            latest = aws.head_object(
                Bucket=BUCKET, Key=aws_key, ExpectedBucketOwner=ACCOUNT
            )
            second, copied = sync_file(latest, first)
            assert copied and second["version_id"] != original_version
            previous = aws.get_object(
                Bucket=BUCKET, Key=aws_key, VersionId=original_version
            )
            with closing(previous["Body"]) as body:
                assert body.read() == original
            assert sync_file(latest, second) == (second, False)
        else:
            expected = original
            assert sync_file(current, first) == (first, False)
        backup = secondary.get_object(Bucket=secondary_bucket, Key=name)
        with closing(backup["Body"]) as restored:
            assert restored.read() == expected
        print(
            f"PASS {folder}: Django AWS upload, signed read, anonymous denial and verified Supabase copy."
        )
    finally:
        secondary.delete_object(Bucket=secondary_bucket, Key=name)
        pages = aws.get_paginator("list_object_versions").paginate(
            Bucket=BUCKET,
            Prefix=aws_key,
            ExpectedBucketOwner=ACCOUNT,
        )
        for page in pages:
            for version in page.get("Versions", []) + page.get("DeleteMarkers", []):
                if version["Key"] == aws_key:
                    aws.delete_object(
                        Bucket=BUCKET,
                        Key=aws_key,
                        VersionId=version["VersionId"],
                        ExpectedBucketOwner=ACCOUNT,
                    )


def main():
    session = boto3.Session(region_name="eu-north-1")
    assert session.client("sts").get_caller_identity()["Account"] == ACCOUNT
    encrypted = session.client("ssm").get_parameter(
        Name="/amaris/aws-staging/storage-mirror/source",
        WithDecryption=True,
    )["Parameter"]
    assert encrypted["Type"] == "SecureString"
    secondary = source_client(PROJECT, "eu-west-1", json.loads(encrypted["Value"]))
    settings.configure(
        SECRET_KEY="synthetic-ci-only",
        STORAGES=aws_file_storages(
            PROJECT, "", access_key="", secret_key="", security_token=""
        ),
    )
    django.setup()
    aws = session.client("s3")
    nonce = uuid4().hex
    for role in ROLES:
        try:
            check(role, aws, secondary, nonce)
        except (
            Exception
        ) as exc:  # noqa: BLE001 - provider errors may include signed URLs and object keys
            code = getattr(exc, "response", {}).get("Error", {}).get("Code", "")
            raise SystemExit(
                f"Staging primary test failed for {role[1]} ({type(exc).__name__} {code})."
            ) from None
    print("Removed disposable staging test files from both providers.")


if __name__ == "__main__":
    main()
