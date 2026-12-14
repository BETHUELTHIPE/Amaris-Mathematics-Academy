"""Archive only checksum-pinned Siyavula learner editions to the existing private staging bucket."""
import base64
import hashlib
import json
import os
import re
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from time import sleep
from urllib.error import HTTPError
from urllib.request import urlopen

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError

from download_reviewed_curriculum import download, read_books

REGION = "eu-north-1"
ACCOUNT = "110156539003"
BUCKET = f"amaris-mathematics-academy-media-stage-{ACCOUNT}-{REGION}"
PREFIX = "curriculum/reviewed-siyavula/v1"
CATALOG = Path(__file__).resolve().parents[1] / "docs" / "curriculum"


def sha256_b64(hex_digest):
    return base64.b64encode(bytes.fromhex(hex_digest)).decode("ascii")


def key_for(book):
    assert book["curriculum"] == "caps" and book["kind"] == "learner"
    assert type(book["grade"]) is int and 7 <= book["grade"] <= 12
    assert book["subject"] in {"mathematics", "mathematical_literacy"}
    assert book["language"] in {"en", "af"}
    assert re.fullmatch("[0-9a-f]{64}", book["sha256"])
    return (
        f'{PREFIX}/caps/grade-{book["grade"]}/{book["subject"]}/{book["language"]}/'
        f'{book["id"]}-{book["sha256"][:16]}.{book["format"]}'
    )


def verify_head(s3, key, size, sha, content_type):
    head = s3.head_object(Bucket=BUCKET, Key=key, ChecksumMode="ENABLED", ExpectedBucketOwner=ACCOUNT)
    assert head["ContentLength"] == size and head.get("ChecksumSHA256") == sha, "S3 object checksum or length mismatch"
    assert head.get("ContentType") == content_type, "S3 object has wrong media type"
    assert head.get("ServerSideEncryption") in {"AES256", "aws:kms", "aws:kms:dsse"}, "S3 encryption not verified"


def put_new(s3, *, key, body, size, digest, content_type, meta):
    checksum = sha256_b64(digest)
    try:
        s3.put_object(
            Bucket=BUCKET, Key=key, ExpectedBucketOwner=ACCOUNT, Body=body,
            ChecksumSHA256=checksum, ContentLength=size, IfNoneMatch="*",
            ContentType=content_type, CacheControl="private, no-store", Metadata=meta,
        )
        outcome = "uploaded"
    except ClientError as err:
        if err.response["ResponseMetadata"]["HTTPStatusCode"] != 412:
            raise
        outcome = "already_present"
    verify_head(s3, key, size, checksum, content_type)
    return outcome


def archive(s3, entry, path):
    for attempt in range(3):
        try:
            book = download(entry, path)
            break
        except OSError:
            if attempt == 2:
                raise
            sleep(2 ** attempt)
    key = key_for(book)
    media = "application/pdf" if book["format"] == "pdf" else "application/epub+zip"
    with (path / book["file"]).open("rb") as handle:
        outcome = put_new(s3, key=key, body=handle, size=book["bytes"], digest=book["sha256"],
                          content_type=media, meta={"license": book["license"], "sha256": book["sha256"],
                                                  "publisher": "Siyavula", "kind": "learner"})
    archived = {k: v for k, v in book.items() if k not in {"file", "expected_bytes", "expected_sha256"}}
    return {**archived, "key": key}, outcome


def assert_private(key):
    try:
        with urlopen(f"https://{BUCKET}.s3.{REGION}.amazonaws.com/{key}", timeout=20):
            raise AssertionError("Unsigned S3 fetch unexpectedly succeeded")
    except HTTPError as err:
        assert err.code == 403, "Expected unsigned requests to be denied by S3"


def main():
    assert os.environ.get("AWS_REGION") == REGION
    assert boto3.client("sts", region_name=REGION).get_caller_identity()["Account"] == ACCOUNT
    s3 = boto3.client("s3", region_name=REGION, config=Config(retries={"max_attempts": 4, "mode": "standard"}))
    assert s3.get_bucket_location(Bucket=BUCKET, ExpectedBucketOwner=ACCOUNT)["LocationConstraint"] == REGION
    block = s3.get_public_access_block(Bucket=BUCKET, ExpectedBucketOwner=ACCOUNT)["PublicAccessBlockConfiguration"]
    assert all(block.get(flag) is True for flag in
               ("BlockPublicAcls", "IgnorePublicAcls", "BlockPublicPolicy", "RestrictPublicBuckets")), "Bucket privacy guard failed"
    approved = read_books(json.loads((CATALOG / "source-catalog.json").read_text()))
    pins = json.loads((CATALOG / "verified-downloads-20261212.json").read_text())["files"]
    entries = []
    for book in approved:
        if book["kind"] != "learner":
            continue
        pin = pins[book["id"]]
        assert re.fullmatch("[0-9a-f]{64}", pin["sha256"]) and 0 < pin["bytes"] <= 200 * 1024**2
        assert not book.get("expected_sha256") or book["expected_sha256"] == pin["sha256"]
        assert not book.get("expected_bytes") or book["expected_bytes"] == pin["bytes"]
        entries.append({**book, "expected_sha256": pin["sha256"], "expected_bytes": pin["bytes"]})
    assert len(entries) == 28
    assert all(book["grade"] in range(7, 13) for book in entries)
    successes, failures, counts = [], [], {"uploaded": 0, "already_present": 0}
    with TemporaryDirectory(prefix="amaris-reviewed-oer-") as location, ThreadPoolExecutor(max_workers=4) as pool:
        files = [(book, pool.submit(archive, s3, book, Path(location))) for book in entries]
        for book, result in files:
            try:
                record, action = result.result()
                counts[action] += 1
                successes.append(record)
                print(f"VERIFIED {book['id']} {action} {record['bytes']} bytes", flush=True)
            except Exception as err:
                failures.append(book["id"])
                if isinstance(err, ClientError):
                    label = err.response["Error"]["Code"]
                else:
                    label = f"{type(err).__name__}: {str(err)[:150]}"
                print(f"FAILED {book['id']} {label}", flush=True)
    print("ARCHIVE_TOTAL", json.dumps({"verified": len(successes), "failures": failures, **counts}, sort_keys=True))
    assert not failures, "Archive incomplete: no completion manifest published"
    manifest = {
        "schema_version": 1, "storage_region": REGION, "licensing_source": "https://www.siyavula.com/read",
        "books": successes,
        "excluded": ["teacher editions", "past exam papers and memorandums without confirmed redistribution rights"],
        "note": "Publisher copies are unaltered with their original notices intact. Storage only; not a live catalogue or AI corpus.",
    }
    encoded = (json.dumps(manifest, ensure_ascii=True, sort_keys=True, indent=2) + "\n").encode("utf-8")
    digest = hashlib.sha256(encoded).hexdigest()
    key = f"{PREFIX}/manifests/learner-textbooks-{digest[:16]}.json"
    assert_private(successes[0]["key"])
    put_new(s3, key=key, body=encoded, size=len(encoded), digest=digest,
            content_type="application/json", meta={"sha256": digest})
    assert_private(key)
    print("PRIVATE_ARCHIVE_VERIFIED", key, sum(b["bytes"] for b in successes), flush=True)


if __name__ == "__main__":
    main()
