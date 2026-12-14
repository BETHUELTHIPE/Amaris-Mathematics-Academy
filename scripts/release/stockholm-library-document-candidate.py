"""Exercise candidate library views with real staging S3 and disposable synthetic rows."""
import hashlib
import json
import os
import re
import uuid
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlsplit
from urllib.request import urlopen

import boto3
from django.conf import settings
from django.urls import reverse
from rest_framework.test import APIClient
from storages.backends.s3 import S3Storage

from content.authentication import SupabaseStudentPrincipal
from content.library_models import LibraryResource
from content.models import StudentRecord

REGION = "eu-north-1"
ACCOUNT = "110156539003"
BUCKET = f"amaris-mathematics-academy-media-stage-{ACCOUNT}-{REGION}"
PREFIXES = ("library/", "curriculum/", "textbooks/", "my-library/", "student-library/",
            "resources/", "public/library/", "public/curriculum/",
            "exam-preparations/", "exam-prep/", "my-exam-preparations/", "number-patterns/",
            "academy-library/", "education/", "knowledge/", "knowledge-base/", "caps/", "ncv/",
            "dbe/", "previous-papers/", "past-papers/", "number_patterns/", "resources/library/")


def download(url, limit):
    try:
        with urlopen(url, timeout=40) as stream:
            return stream.status, stream.headers.get("Content-Disposition", ""), stream.read(limit + 1)
    except HTTPError as exc:
        return exc.code, "", b""
    except OSError:
        return 0, "", b""


def main():
    assert os.environ["AWS_REGION"] == REGION
    assert boto3.client("sts", region_name=REGION).get_caller_identity()["Account"] == ACCOUNT
    config=settings.DATABASES["default"]
    assert config["ENGINE"]=="django.db.backends.sqlite3" and config["NAME"]=="/tmp/amaris-download-isolated.sqlite3"
    s3=boto3.client("s3",region_name=REGION)
    assert s3.get_bucket_location(Bucket=BUCKET,ExpectedBucketOwner=ACCOUNT)["LocationConstraint"]==REGION
    catalog={}
    for prefix in PREFIXES:
        for page in s3.get_paginator("list_objects_v2").paginate(Bucket=BUCKET,Prefix=prefix,ExpectedBucketOwner=ACCOUNT):
            for q in page.get("Contents",[]):
                key=q["Key"]
                if (key.casefold().endswith(".pdf") and 1024<=q["Size"]<=10*1024*1024 and
                    not re.search(r"@|fixture|canary|(?:^|/)(?:users|learners|students|submissions|uploads)(?:/|$)",key,re.I)):
                    catalog[key]=q
    refs={}
    for key,row in sorted(catalog.items(), key=lambda item:(item[1]["Size"],item[0])):
        name=key.casefold()
        if ("siyavula" in name or "textbook" in name or "learner" in name) and re.search(r"mathemat|math|wiskunde",name):
            refs.setdefault("textbook",row)
        if re.search(r"number[ /_-]*(?:patterns?|sequences?)|getal[ /_-]*patrone",name):
            refs.setdefault("number_patterns",row)
    assert "textbook" in refs,"No bounded staged textbook PDF found in the reviewed teaching prefixes"

    student = StudentRecord.objects.create(supabase_user_id=uuid.uuid4(), email="download-qa@example.test",
                                           first_name="Synthetic", last_name="Download")
    storage=S3Storage(bucket_name=BUCKET,region_name=REGION,default_acl=None,
                      querystring_auth=True,querystring_expire=300,addressing_style="virtual")
    LibraryResource._meta.get_field("file").storage=storage
    client=APIClient(HTTP_HOST="localhost")
    row = refs["textbook"]
    key = row["Key"]
    obj = s3.get_object(Bucket=BUCKET, Key=key, ExpectedBucketOwner=ACCOUNT)
    with obj["Body"] as stream:
        expected = stream.read(row["Size"] + 1)
    assert expected.startswith(b"%PDF-") and len(expected) == row["Size"]
    filename = "staging-textbook-qa.pdf"
    record = LibraryResource.objects.create(
        title="Textbook QA", resource_type=LibraryResource.Kind.TEXTBOOK,
        subject="Mathematics", level="QA", file=key, original_name=filename,
        size_bytes=len(expected), content_type="application/pdf",
        is_published=True, sharing_permitted=True,
    )
    principal = SupabaseStudentPrincipal(student, str(student.supabase_user_id), student.email)
    route = reverse("student-library-download", args=[record.pk])
    for suffix, disposition in (("?view=inline", "inline"), ("", "attachment")):
        client.force_authenticate(user=None)
        assert client.get(route + suffix, secure=True).status_code == 401
        client.force_authenticate(user=principal)
        response = client.get(route + suffix, secure=True)
        assert response.status_code == 302, (disposition, response.status_code)
        assert response["Cache-Control"] == "private, no-store"
        location = response["Location"]
        parsed = urlsplit(location)
        assert parsed.scheme == "https" and parsed.hostname in {
            f"{BUCKET}.s3.amazonaws.com", f"{BUCKET}.s3.{REGION}.amazonaws.com",
        }
        assert parse_qs(parsed.query).get("X-Amz-Expires") == ["300"]
        status, header, body = download(location, len(expected))
        assert status == 200 and header.startswith(disposition) and filename in header
        assert hashlib.sha256(body).digest() == hashlib.sha256(expected).digest()
        unsigned, _, _ = download(parsed._replace(query="", fragment="").geturl(), 0)
        assert unsigned == 403
        print("LIBRARY_S3_EVIDENCE", json.dumps({"mode": disposition, "bytes": len(body), "http": status,
                                                "sha256_matches": True, "unsigned_http": unsigned}), flush=True)
    for updates in ({"is_published": False}, {"is_published": True, "sharing_permitted": False}):
        LibraryResource.objects.filter(pk=record.pk).update(**updates)
        assert client.get(route + "?view=inline", secure=True).status_code == 404
        assert client.get(route, secure=True).status_code == 404
    print("LIBRARY_ACCESS_BOUNDARIES_OK", flush=True)


if __name__ == "__main__":
    main()
