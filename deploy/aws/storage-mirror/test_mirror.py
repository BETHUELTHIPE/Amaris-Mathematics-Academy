import io
import json
import unittest
from datetime import datetime, timezone
from urllib.parse import unquote, urlsplit

from botocore.exceptions import ClientError

from mirror import (
    FOLDERS,
    MANIFEST,
    RECOVERY_MANIFEST,
    sha256_b64,
    source_client,
    sync,
    sync_to_supabase,
)


class Source:
    def __init__(self):
        self.files = {"students": {}, "tutors": {}, "django-admin": {}}
        self.short_read = False

    def get_paginator(self, operation):
        return self

    def paginate(self, *, Bucket):
        yield {
            "Contents": [
                {
                    "Key": key,
                    "Size": len(content),
                    "ETag": sha256_b64(content),
                    "LastModified": datetime(2026, 11, 29, tzinfo=timezone.utc),
                }
                for key, content in self.files[Bucket].items()
            ]
        }

    def get_object(self, *, Bucket, Key, IfMatch):
        content = self.files[Bucket][Key]
        return {
            "Body": io.BytesIO(content[:1] if self.short_read else content),
            "ETag": sha256_b64(content),
            "ContentLength": len(content),
            "ContentType": "application/pdf",
        }


class Destination:
    def __init__(self):
        self.objects = {}

    def get_paginator(self, operation):
        return self

    def paginate(self, *, Bucket, Prefix):
        yield {
            "Contents": [
                {
                    "Key": key,
                    "ETag": versions[-1]["ETag"],
                    "Size": versions[-1]["ContentLength"],
                }
                for key, versions in self.objects.items()
                if key.startswith(Prefix)
            ]
        }

    def head_object(self, *, Bucket, Key, **options):
        if Key not in self.objects:
            raise ClientError({"Error": {"Code": "404"}}, "HeadObject")
        return self.objects[Key][-1]

    def get_object(self, *, Bucket, Key, **options):
        return {
            **self.objects[Key][-1],
            "Body": io.BytesIO(self.objects[Key][-1]["Body"]),
        }

    def put_object(self, *, Bucket, Key, Body, **options):
        versions = self.objects.setdefault(Key, [])
        if (options.get("IfNoneMatch") == "*" and versions) or (
            "IfMatch" in options
            and (not versions or options["IfMatch"] != versions[-1]["ETag"])
        ):
            raise ClientError({"Error": {"Code": "PreconditionFailed"}}, "PutObject")
        payload = Body if isinstance(Body, bytes) else Body.read()
        result = {
            "Body": payload,
            "Metadata": options.get("Metadata", {}),
            "ETag": sha256_b64(payload),
            "VersionId": str(len(versions) + 1),
            "ContentLength": len(payload),
            "ChecksumSHA256": sha256_b64(payload),
        }
        versions.append(result)
        return result


class MirrorTests(unittest.TestCase):
    def setUp(self):
        self.source = Source()
        self.destination = Destination()
        self.scope = {folder: folder for folder in FOLDERS}

    def scan(self):
        return sync(
            self.source, self.destination, "aws-test", "safe-project", self.scope
        )

    def manifest(self):
        return json.loads(self.destination.objects[MANIFEST][-1]["Body"])

    def test_legacy_supabase_student_bucket_is_signed_with_original_name(self):
        source = source_client(
            "epkcuseloinygkakxxdu",
            "us-east-1",
            {"access_key": "synthetic", "secret_key": "synthetic"},
        )
        url = source.generate_presigned_url(
            "get_object",
            Params={"Bucket": "Amaris Mathematics Academy", "Key": "document.pdf"},
        )
        self.assertEqual(
            unquote(urlsplit(url).path),
            "/storage/v1/s3/Amaris Mathematics Academy/document.pdf",
        )

    def test_copy_versions_updates_and_preserves_removed_files_for_recovery(self):
        key = "applicant/scan.pdf"
        self.source.files["tutors"][key] = b"first version"
        self.assertEqual(self.scan()["copied"], 1)
        first = self.manifest()["folders"]["tutors"][key]
        self.assertEqual(first["sha256"], sha256_b64(b"first version"))
        self.assertIn("students/", self.destination.objects)
        self.assertIn("django-admin/", self.destination.objects)
        self.assertEqual(self.scan()["copied"], 0)
        self.assertEqual(len(self.destination.objects[MANIFEST]), 1)

        self.source.files["tutors"][key] = b"second version"
        self.assertEqual(self.scan()["copied"], 1)
        second = self.manifest()["folders"]["tutors"][key]
        self.assertNotEqual(first["version_id"], second["version_id"])

        del self.source.files["tutors"][key]
        self.assertEqual(self.scan()["counts"]["tutors"], 0)
        self.assertEqual(self.manifest()["folders"]["tutors"], {})
        self.assertEqual(
            [v["Body"] for v in self.destination.objects[f"tutors/{key}"]],
            [b"first version", b"second version"],
        )

    def test_incomplete_source_leaves_previous_recovery_manifest_usable(self):
        self.source.files["students"]["work.pdf"] = b"original"
        self.scan()
        before = self.manifest()
        self.source.files["students"]["work.pdf"] = b"updated"
        self.source.short_read = True
        with self.assertRaisesRegex(ValueError, "incomplete"):
            self.scan()
        self.assertEqual(self.manifest(), before)
        self.source.short_read = False
        self.assertEqual(self.scan()["copied"], 1)

    def test_aws_primary_copies_to_supabase_and_never_writes_aws_file_keys(self):
        recovery = Destination()
        aws_key = "tutors/application/document.pdf"
        supabase_key = aws_key.removeprefix("tutors/")
        aws = self.destination
        aws.put_object(Bucket="aws-test", Key="tutors/", Body=b"")
        aws.put_object(Bucket="aws-test", Key=aws_key, Body=b"primary copy")
        recovery.put_object(Bucket="tutors", Key=supabase_key, Body=b"older copy--")

        def back_up():
            return sync_to_supabase(
                aws, "aws-test", recovery, "safe-project", self.scope
            )

        self.assertEqual(back_up()["copied"], 1)
        self.assertEqual(recovery.objects[supabase_key][-1]["Body"], b"primary copy")
        self.assertEqual(len(aws.objects[aws_key]), 1)
        self.assertEqual(back_up()["copied"], 0)
        self.assertEqual(len(aws.objects[RECOVERY_MANIFEST]), 1)
        del aws.objects[aws_key]
        self.assertEqual(back_up()["counts"]["tutors"], 0)
        self.assertEqual(recovery.objects[supabase_key][-1]["Body"], b"primary copy")
