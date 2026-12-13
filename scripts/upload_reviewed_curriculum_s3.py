"""Upload reviewed originals only; never enable an unreviewed AI corpus.

The inventory is not a topic manifest. Policy/ATP review and exam usage rights
remain mandatory before publishing a release. No bucket or IAM changes.
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import re
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory

import boto3
from botocore.exceptions import ClientError

from download_reviewed_curriculum import download, read_books

ACCOUNT = "110156539003"
REGION = "eu-north-1"
ROOT = Path(__file__).resolve().parents[1]
CATALOG = ROOT / "docs/curriculum/source-catalog.json"
PINS = ROOT / "docs/curriculum/verified-downloads-20261212.json"


def scope(entry):
    grade = entry["grade"]
    subject = entry["subject"].replace("_", "-")
    language = entry["language"]
    if (subject not in ("mathematics", "mathematical-literacy") or language not in ("en", "af")):
        raise ValueError("Unsupported archive scope")
    if entry["curriculum"] == "ncv":
        level = entry.get("level")
        if type(level) is not int or level not in (2, 3, 4) or type(grade) is not int or grade not in (10, 11, 12):
            raise ValueError("Unsupported NC(V) archive scope")
        return f"curriculum/v1/ncv/level-{level}/{subject}/{language}"
    if (entry["curriculum"] != "caps" or type(grade) is not int or grade not in range(7, 13)
            or (grade < 10 and subject != "mathematics")):
        raise ValueError("Unsupported archive scope")
    return f"curriculum/v1/caps/grade-{grade}/{subject}/{language}"


def book_key(entry, digest):
    if not re.fullmatch("[a-f0-9]{64}", digest):
        raise ValueError("Invalid pinned checksum")
    category = "textbooks" if entry["kind"] == "learner" else "teacher-guides"
    return f"{scope(entry)}/{category}/{entry['id']}/{digest}.{entry['format']}"


def inventory():
    catalog = json.loads(CATALOG.read_text())
    pins = json.loads(PINS.read_text())["files"]
    books = read_books(catalog)
    if set(pins) != {row["id"] for row in books}:
        raise ValueError("Missing or unexpected reviewed book pin")
    result = []
    for row in books:
        pin = pins[row["id"]]
        if type(pin["bytes"]) is not int or not 0 < pin["bytes"] <= 200 * 1024**2:
            raise ValueError("Invalid pinned size")
        if row["kind"] not in ("learner", "teacher"):
            raise ValueError("Invalid archive kind")
        result.append({**row, "expected_sha256": pin["sha256"], "expected_bytes": pin["bytes"],
                       "object_key": book_key(row, pin["sha256"])})
    return result, catalog["link_only"]


def guard(bucket):
    if (os.getenv("AMARIS_LIVE_QA_ENVIRONMENT") != "staging"
            or not re.fullmatch(r"[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]", bucket)
            or not re.search(r"(?:^|[-.])stag(?:e|ing)(?:[-.]|$)", bucket)):
        raise RuntimeError("Explicit existing staging curriculum bucket required")
    if boto3.client("sts", region_name=REGION).get_caller_identity()["Account"] != ACCOUNT:
        raise RuntimeError("Unexpected AWS account")
    client = boto3.client("s3", region_name=REGION)
    args = {"Bucket": bucket, "ExpectedBucketOwner": ACCOUNT}
    if client.get_bucket_location(**args)["LocationConstraint"] != REGION:
        raise RuntimeError("Unexpected bucket region")
    config = client.get_public_access_block(**args)["PublicAccessBlockConfiguration"]
    if not all(config.get(key) is True for key in
               ("BlockPublicAcls", "IgnorePublicAcls", "BlockPublicPolicy", "RestrictPublicBuckets")):
        raise RuntimeError("Bucket public access protection incomplete")
    return client


def sha64(digest):
    return base64.b64encode(bytes.fromhex(digest)).decode("ascii")


def existing(client, bucket, key, digest, size):
    args = {"Bucket": bucket, "Key": key, "ExpectedBucketOwner": ACCOUNT}
    try:
        head = client.head_object(**args, ChecksumMode="ENABLED")
    except ClientError as exc:
        if exc.response["Error"]["Code"] in ("404", "NoSuchKey", "NotFound"):
            return False
        raise
    if head["ContentLength"] != size or head.get("ChecksumSHA256") != sha64(digest):
        raise RuntimeError("Existing object does not match reviewed bytes; refusing overwrite")
    if head.get("ServerSideEncryption") not in ("AES256", "aws:kms", "aws:kms:dsse"):
        raise RuntimeError("Existing object encryption missing")
    return True


def archive_one(client, bucket, row, work):
    digest, size, key = row["expected_sha256"], row["expected_bytes"], row["object_key"]
    state = "already-present"
    if not existing(client, bucket, key, digest, size):
        receipt = download(row, work)
        with (work / receipt["file"]).open("rb") as data:
            client.put_object(Bucket=bucket, Key=key, ExpectedBucketOwner=ACCOUNT, Body=data,
                              ContentLength=size, ChecksumSHA256=sha64(digest), IfNoneMatch="*",
                              ContentType="application/pdf" if row["format"] == "pdf" else "application/epub+zip",
                              ServerSideEncryption="AES256", CacheControl="private, no-store",
                              Metadata={"sha256": digest, "license": row["license"], "publisher": "Siyavula",
                                        "use": row["use"]})
        if not existing(client, bucket, key, digest, size):
            raise RuntimeError("Upload did not verify")
        state = "uploaded"
    return {**row, "sha256": digest, "bytes": size, "status": state,
            "approved_for_ai": False, "corpus_candidate": row["use"] == "corpus_candidate"}


def save_metadata(client, bucket, prefix, payload):
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True, indent=2).encode() + b"\n"
    digest = hashlib.sha256(raw).hexdigest()
    key = f"{prefix}/{digest}.json"
    if not existing(client, bucket, key, digest, len(raw)):
        client.put_object(Bucket=bucket, Key=key, ExpectedBucketOwner=ACCOUNT, Body=raw,
                          ContentType="application/json", ContentLength=len(raw), ChecksumSHA256=sha64(digest),
                          IfNoneMatch="*", ServerSideEncryption="AES256", CacheControl="private, no-store")
        if not existing(client, bucket, key, digest, len(raw)):
            raise RuntimeError("Inventory did not verify")
    return key


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--plan", action="store_true")
    parser.add_argument("--report", type=Path, required=True)
    args = parser.parse_args()
    books, links = inventory()
    report = {"expected": len(books), "verified": [], "failed": [],
              "source_links_only": links, "release_activated": False}
    args.report.parent.mkdir(parents=True, exist_ok=True)
    if args.plan:
        report["planned"] = books
    else:
        bucket = os.environ.get("AMARIS_MATH_CURRICULUM_BUCKET", "").strip()
        client = guard(bucket)
        with TemporaryDirectory(prefix="amaris-open-books-") as directory:
            with ThreadPoolExecutor(max_workers=4) as pool:
                pending = [(row, pool.submit(archive_one, client, bucket, row, Path(directory))) for row in books]
                for row, future in pending:
                    try:
                        report["verified"].append(future.result())
                    except Exception as exc:
                        report["failed"].append({"id": row["id"], "error_type": type(exc).__name__})
        if not report["failed"]:
            # Separate inventory namespace; never write active manifest.json.
            stable = [{k: v for k, v in row.items() if k != "status"} for row in report["verified"]]
            for name in sorted({scope(row) for row in stable}):
                save_metadata(client, bucket, name + "/archive-inventory",
                              {"schema_version": 1, "books": [row for row in stable if scope(row) == name]})
            report["catalog_key"] = save_metadata(client, bucket, "curriculum/v1/archive-inventory",
                {"schema_version": 1, "books": stable, "links_only": links, "release_activated": False})
    args.report.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n")
    print(f"Expected {len(books)}; verified {len(report['verified'])}; failed {len(report['failed'])}.")
    if args.plan:
        print("Plan only; no AWS writes.")
    return bool(report["failed"])


if __name__ == "__main__":
    raise SystemExit(main())
