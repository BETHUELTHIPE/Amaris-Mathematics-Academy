"""Validate original open textbooks for redistribution, without altering the books."""
import argparse
import json
import os
from pathlib import Path

from archive_ieb_curriculum_s3 import plan as ieb_plan
from upload_reviewed_curriculum_s3 import ROOT, ACCOUNT, existing, guard, inventory, save_metadata

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--plan", action="store_true")
    parser.add_argument("--report", type=Path, required=True)
    args = parser.parse_args()
    document = json.loads((ROOT / "backend/content/student_textbook_catalog.json").read_text())
    originals, _ = inventory()
    _, ieb = ieb_plan()
    expected = {row["object_key"]: row for row in originals + ieb if row["kind"] == "learner"}
    books = document["books"]
    assert document["schema_version"] == 1
    assert len(books) == len({row["id"] for row in books}) == len(expected) == 80
    assert {row["key"] for row in books} == set(expected)
    counts = {}
    for book in books:
        original = expected[book["key"]]
        assert book["license"] in ("CC-BY-3.0", "CC-BY-ND-3.0")
        assert book["license"] == original["license"] and book["license_url"] == original["license_url"]
        assert book["source_url"] == original["asset"] and book["publisher"] == original["publisher"]
        assert book["sha256"] == original["expected_sha256"] and book["bytes"] == original["expected_bytes"]
        assert book["format"] == original["format"] and book["curriculum"] == original["curriculum"]
        counts[book["curriculum"]] = counts.get(book["curriculum"], 0) + 1
    report = {"expected_entries": len(books), "unique_original_files": len({row["sha256"] for row in books}),
              "by_curriculum": counts, "verified_entries": 0, "catalogue_saved": False,
              "teacher_guides_excluded": len(originals) + len(ieb) - len(books), "ecs_activated": False}
    if not args.plan:
        bucket = os.environ["AMARIS_MATH_CURRICULUM_BUCKET"]
        client = guard(bucket)
        for book in books:
            if not existing(client, bucket, book["key"], book["sha256"], book["bytes"]):
                raise RuntimeError("Original learner textbook missing")
            head = client.head_object(Bucket=bucket, Key=book["key"], ExpectedBucketOwner=ACCOUNT)
            assert head["ContentType"] == ("application/pdf" if book["format"] == "pdf" else "application/epub+zip")
            report["verified_entries"] += 1
        report["catalogue_key"] = save_metadata(client, bucket, "curriculum/v1/student-library/catalogue", document)
        report["catalogue_saved"] = True
        save_metadata(client, bucket, "curriculum/v1/student-library/verification", report)
    args.report.write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps(report))

if __name__ == "__main__":
    main()
