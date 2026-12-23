"""IEB archive: checked open books + bibliographic links only for restricted papers."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory

from upload_reviewed_curriculum_s3 import (
    ACCOUNT, ROOT, existing, guard, inventory, save_metadata, sha64,
)

SOURCE = ROOT / "docs/curriculum/ieb-source-catalog.json"


def plan():
    catalog = json.loads(SOURCE.read_text())
    if catalog["curriculum"] != "ieb" or catalog["rights"]["commercial_ai_reproduction_cleared"] is not False:
        raise ValueError("Unreviewed IEB rights configuration")
    if {s["subject"] for s in catalog["subjects"]} != {"mathematics", "mathematical-literacy"}:
        raise ValueError("Incomplete subjects")
    official = "https://www.ieb.co.za/assessment/high-schools/national-senior-certificate/nsc-past-papers"
    if catalog["official_exams"] != official:
        raise ValueError("Examination sources must be directly from IEB")
    for subject in catalog["subjects"]:
        if subject["reference_index"] != official or any(row.get("source") != official for row in subject["years"]):
            raise ValueError("Third-party examination sources are forbidden")
        if subject["grade"] != 12 or [r["year"] for r in subject["years"]] != list(range(2025, 2014, -1)):
            raise ValueError("Incomplete year coverage")
        if any(row["approved_for_ai"] is not False for row in subject["years"]):
            raise ValueError("Uncleared examination references")
    books, _ = inventory()
    return catalog, [{**book, "curriculum": "ieb", "original_curriculum": "caps",
                      "source_key": book["object_key"],
                      "object_key": book["object_key"].replace("curriculum/v1/caps/", "curriculum/v1/ieb/", 1),
                      "alignment": "CAPS-aligned supplementary text; IEB SAG review required",
                      "approved_for_ai": False} for book in books if book["curriculum"] == "caps"]


def archive_book(client, bucket, row, tmp):
    digest, size = row["expected_sha256"], row["expected_bytes"]
    key, original = row["object_key"], row["source_key"]
    if not existing(client, bucket, original, digest, size):
        raise RuntimeError("Previously verified CAPS original missing")
    if existing(client, bucket, key, digest, size):
        return
    target = tmp / (row["id"] + "." + row["format"])
    response = client.get_object(Bucket=bucket, Key=original, ExpectedBucketOwner=ACCOUNT)
    body = response["Body"]
    sha = hashlib.sha256()
    count = 0
    try:
        with target.open("wb") as out:
            for chunk in body.iter_chunks(1024**2):
                count += len(chunk)
                if count > size:
                    raise RuntimeError("Unexpected original size")
                sha.update(chunk)
                out.write(chunk)
    finally:
        body.close()
    if count != size or sha.hexdigest() != digest:
        raise RuntimeError("Original bytes failed re-verification")
    try:
        with target.open("rb") as data:
            client.put_object(Bucket=bucket, Key=key, ExpectedBucketOwner=ACCOUNT, Body=data,
                              ContentLength=size, ChecksumSHA256=sha64(digest), IfNoneMatch="*",
                              ContentType="application/pdf" if row["format"] == "pdf" else "application/epub+zip",
                              ServerSideEncryption="AES256", CacheControl="private, no-store",
                              Metadata={"sha256": digest, "license": row["license"], "publisher": "Siyavula",
                                        "use": row["use"], "alignment": "caps-supplementary-not-ieb-issued"})
    finally:
        target.unlink(missing_ok=True)
    if not existing(client, bucket, key, digest, size):
        raise RuntimeError("IEB copy did not verify")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--plan", action="store_true")
    parser.add_argument("--report", type=Path, required=True)
    args = parser.parse_args()
    catalog, books = plan()
    report = {"verified_books": 0, "expected_books": len(books), "year_indexes": 0,
              "restricted_exam_files_uploaded": 0, "release_activated": False}
    if not args.plan:
        bucket = os.environ["AMARIS_MATH_CURRICULUM_BUCKET"]
        client = guard(bucket)
        with TemporaryDirectory() as directory:
            for row in books:
                archive_book(client, bucket, row, Path(directory))
                report["verified_books"] += 1
        root = "curriculum/v1/ieb"
        # Link records cannot satisfy the active topic manifest schema.
        for subject in catalog["subjects"]:
            base = f"{root}/grade-12/{subject['subject']}"
            for year in subject["years"]:
                save_metadata(client, bucket, f"{base}/exam-references/{year['year']}",
                              {**year, "curriculum": "ieb", "grade": 12,
                               "subject": subject["subject"], "reference_index": subject["reference_index"],
                               "official_source": catalog["official_exams"], "rights": catalog["rights"]})
                report["year_indexes"] += 1
        save_metadata(client, bucket, root + "/policy-references", {
            "official_guidelines": catalog["official_guidelines"], "academic_basis": catalog["academic_basis"],
            "official_caps_senior": catalog["official_caps_senior"],
            "official_caps_fet": catalog["official_caps_fet"], "rights": catalog["rights"]})
        save_metadata(client, bucket, root + "/archive-inventory", {"books": books, "sources": catalog,
                      "release_activated": False})
    args.report.write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps(report))


if __name__ == "__main__":
    main()
