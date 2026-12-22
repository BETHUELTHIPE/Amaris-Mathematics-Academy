"""Isolated authorized Tutor Library flow against the real Stockholm S3 archive."""

import base64
import json
import os
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlsplit
from urllib.request import Request, urlopen
from uuid import uuid4

import boto3
from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.urls import reverse
from rest_framework.test import APIClient

from content import tutor_textbook_archive as archive
from content.authentication import SupabaseStudentAuthentication


def main():
    assert os.environ["AWS_REGION"] == archive.REGION and archive.enabled()
    assert settings.DATABASES["default"]["ENGINE"] == "django.db.backends.sqlite3"
    assert settings.DATABASES["default"]["NAME"] == "/tmp/amaris-tutor-archive-probe.sqlite3"
    assert boto3.client("sts", region_name=archive.REGION).get_caller_identity()["Account"] == archive.ACCOUNT_ID
    teacher = get_user_model().objects.create_user("archive-qa-tutor", email="archive-tutor@example.test")
    teacher.groups.add(Group.objects.create(name="Tutors"))
    client = APIClient(HTTP_HOST="localhost")
    identity = {"id": str(uuid4()), "email": teacher.email, "email_confirmed_at": "2026-12-14T00:00:00Z"}
    student_identity = {**identity, "id": str(uuid4()), "email": "archive-student@example.test"}
    auth = {"HTTP_AUTHORIZATION": "Bearer synthetic-archive-test", "secure": True}
    shelf = reverse("tutor-library")

    assert client.get(shelf, secure=True).status_code == 401
    with patch.object(SupabaseStudentAuthentication, "_validate_token", return_value=identity):
        result = client.get(shelf, **auth)
        assert result.status_code == 200
        listed = result.data["archive_textbooks"]
        assert len(listed) == 28 and sum(x["bytes"] for x in listed) == 1020649400
        assert all("key" not in x and "url" not in x for x in listed)
        for book in archive.books().values():
            info = archive.s3().head_object(
                Bucket=archive.BUCKET, Key=archive.archive_key(book), ExpectedBucketOwner=archive.ACCOUNT_ID,
                ChecksumMode="ENABLED",
            )
            assert info["ContentLength"] == book["bytes"]
            assert info.get("ChecksumSHA256") == base64.b64encode(bytes.fromhex(book["sha256"])).decode("ascii")
        for file_format in ("pdf", "epub"):
            item = next(x for x in listed if x["format"] == file_format)
            route = reverse("tutor-library-download", args=[item["id"]])
            for mode in (("inline", "attachment") if file_format == "pdf" else ("attachment",)):
                response = client.get(route + ("?view=inline" if mode == "inline" else ""), **auth)
                assert response.status_code == 302, (file_format, mode, response.status_code)
                assert response["Cache-Control"] == "private, no-store"
                link = response["Location"]
                signed = urlsplit(link)
                assert signed.scheme == "https"
                assert signed.hostname == f"{archive.BUCKET}.s3.{archive.REGION}.amazonaws.com"
                assert parse_qs(signed.query).get("X-Amz-Expires") == ["300"]
                with urlopen(Request(link, headers={"Range": "bytes=0-63"}), timeout=30) as document:
                    assert document.status == 206
                    assert document.headers["Content-Disposition"].startswith(mode)
                    assert document.read().startswith(b"%PDF-" if file_format == "pdf" else b"PK\x03\x04")
                try:
                    with urlopen(signed._replace(query="").geturl(), timeout=20):
                        raise AssertionError("Unsigned archive fetch unexpectedly succeeded")
                except HTTPError as err:
                    assert err.code == 403
                print(f"PRIVATE_TUTOR_TEXTBOOK_RANGE {file_format} {mode} HTTP_206 unsigned_403", flush=True)
            assert client.get(route, secure=True).status_code == 401
            with patch.object(SupabaseStudentAuthentication, "_validate_token",
                              return_value=student_identity):
                assert client.get(route, **auth).status_code == 401
                assert client.get(reverse("student-library-download", args=[item["id"]]), **auth).status_code == 404

    print("TUTOR_ARCHIVE_VERIFIED", json.dumps({"listed": 28, "s3_checksums_match": 28,
                                               "student_denied": True, "signed_out_denied": True}), flush=True)


if __name__ == "__main__":
    main()
