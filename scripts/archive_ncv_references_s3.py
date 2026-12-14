"""Private NC(V) bibliography only; no uncleared exam or policy PDF copying."""
import argparse
import json
import os
from pathlib import Path

from upload_reviewed_curriculum_s3 import ROOT, guard, inventory, existing, save_metadata

DHET = "https://www.dhet.gov.za/SitePages/DocCurriculumDocuments.aspx"
COLLEGE = "https://www.swgc.co.za/ncv/"
DHET_ML = {
    3: "https://www.dhet.gov.za/National%20Certificates%20NQF%20Level%203/NC%28Vocational%29%20Subject%20Guidelines%20Level%203/Fundamentals/Mathematical%20Literacy.pdf",
    4: "https://www.dhet.gov.za/National%20Certificates%20NQF%20Level%204/NC%28Vocational%29%20Subject%20Guidelines%20Level%204/Fundamentals/Mathematical%20Literacy%20%28SG%29.pdf",
}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--plan", action="store_true")
    parser.add_argument("--report", type=Path, required=True)
    args = parser.parse_args()
    plan = json.loads((ROOT / "docs/curriculum/ncv-topic-sequences.json").read_text())
    books, _ = inventory()
    books = [row for row in books if row["curriculum"] == "ncv"]
    assert len(books) == 24
    scopes = plan["scopes"]
    assert {(s["level"], s["subject"]) for s in scopes} == {
        (n, subject) for n in (2, 3, 4) for subject in ("mathematics", "mathematical-literacy")}
    report = {"books_verified": 0, "expected_books": len(books), "policy_records": 0,
              "year_reference_records": 0, "actual_exam_pdfs_uploaded": 0, "release_activated": False}
    if not args.plan:
        bucket = os.environ["AMARIS_MATH_CURRICULUM_BUCKET"]
        client = guard(bucket)
        for row in books:
            if not existing(client, bucket, row["object_key"], row["expected_sha256"], row["expected_bytes"]):
                raise RuntimeError("NC(V) reviewed original not yet present")
            report["books_verified"] += 1
        for scope in scopes:
            level, subject = scope["level"], scope["subject"]
            base = f"curriculum/v1/ncv/level-{level}/{subject}"
            newer = DHET_ML.get(level) if subject == "mathematical-literacy" else None
            save_metadata(client, bucket, base + "/policy-references", {
                "level": level, "subject": subject, "curriculum": "ncv",
                "historical_subject_guideline": scope["subject_guideline_url"],
                "additional_dhet_guideline": newer,
                "assessment_index": scope["assessment_index_url"],
                "official_dhet_catalogue": DHET, "approved_for_ai": False,
                "status": "current syllabus amendment and rights review required"})
            report["policy_records"] += 1
            for year in range(2015, 2026):
                save_metadata(client, bucket, f"{base}/exam-references/{year}", {
                    "curriculum": "ncv", "level": level, "subject": subject, "year": year,
                    "official_authority": "DHET", "official_discovery_index": DHET,
                    "public_college_discovery_index": COLLEGE, "question_papers": [],
                    "memoranda": [], "approved_for_ai": False,
                    "status": "acquisition, exact pairing and reuse-rights review pending"})
                report["year_reference_records"] += 1
        save_metadata(client, bucket, "curriculum/v1/ncv/reference-inventory", report)
    args.report.write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps(report))


if __name__ == "__main__":
    main()
