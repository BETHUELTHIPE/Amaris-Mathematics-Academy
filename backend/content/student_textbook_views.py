"""Open textbook shelf; no AI subscription, no arbitrary storage keys."""

import base64
import json
import os
from pathlib import Path

import boto3
from botocore.config import Config
from django.http import HttpResponseRedirect
from django.utils.http import content_disposition_header
from drf_spectacular.utils import extend_schema
from rest_framework.exceptions import NotFound, ValidationError
from rest_framework.response import Response

from .library_views import LibraryStorageUnavailable, PrivateLibraryView
from .student_curriculum import student_scope


def s3():
    # Library is independent of AI Tutor flags, secrets and provider access.
    return boto3.client(
        "s3", region_name="eu-north-1", config=Config(connect_timeout=4, read_timeout=18, retries={"max_attempts": 1})
    )


BOOKS = json.loads(Path(__file__).with_name("student_textbook_catalog.json").read_text())["books"]
BY_ID = {row["id"]: row for row in BOOKS}
MIME = {"pdf": "application/pdf", "epub": "application/epub+zip"}


def textbook_matches(row, student):
    curriculum, level = student_scope(student)
    if not curriculum or row["curriculum"] != curriculum:
        return False
    if curriculum not in ("caps", "ieb"):
        # The archived NC(V) aliases only point to CAPS originals. Their
        # level equivalence has not been reviewed for scoped student access.
        return False
    return level == f"Grade {row['level']}" and row["source_grade"] == row["level"]


def metadata(row):
    return {k: v for k, v in row.items() if k not in ("key", "sha256")}


@extend_schema(exclude=True)
class StudentTextbookListView(PrivateLibraryView):
    def get(self, request):
        return Response(
            {
                "books": [metadata(row) for row in BOOKS if textbook_matches(row, request.user.student)],
                "license_note": (
                    "Original unmodified editions. Retain original attribution and licence notices. IEB and "
                    "NC(V) materials are supplementary, not complete official textbooks."
                ),
            }
        )


@extend_schema(exclude=True)
class StudentTextbookFileView(PrivateLibraryView):
    def get(self, request, book_id):
        row = BY_ID.get(book_id)
        if not row or not textbook_matches(row, request.user.student):
            raise NotFound("Textbook not found.")
        mode = request.query_params.get("mode", "download")
        if mode not in ("read", "download") or (mode == "read" and row["format"] != "pdf"):
            raise ValidationError("Choose PDF reading or download the original edition.")
        try:
            bucket = os.environ["AMARIS_MATH_CURRICULUM_BUCKET"].strip()
            if not bucket:
                raise ValueError("Curriculum bucket missing")
            client = s3()
            args = {"Bucket": bucket, "Key": row["key"], "ExpectedBucketOwner": "110156539003"}
            head = client.head_object(**args, ChecksumMode="ENABLED")
            digest = base64.b64encode(bytes.fromhex(row["sha256"])).decode()
            if (
                head["ContentLength"] != row["bytes"]
                or head.get("ChecksumSHA256") != digest
                or head.get("ServerSideEncryption") not in ("AES256", "aws:kms", "aws:kms:dsse")
                or head.get("ContentType") != MIME[row["format"]]
            ):
                raise ValueError("Original textbook verification failed")
            url = client.generate_presigned_url(
                "get_object",
                Params={
                    "Bucket": bucket,
                    "Key": row["key"],
                    "ResponseContentDisposition": content_disposition_header(
                        mode == "download", book_id + "." + row["format"]
                    ),
                    "ResponseContentType": MIME[row["format"]],
                    "ResponseCacheControl": "private, no-store",
                },
                ExpiresIn=900,
            )
            response = HttpResponseRedirect(url)
            response["Referrer-Policy"] = "no-referrer"
            return response
        except Exception as exc:
            raise LibraryStorageUnavailable("The verified textbook could not be opened. Please try again.") from exc
