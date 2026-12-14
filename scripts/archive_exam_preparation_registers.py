"""Private acquisition registers: no claims of actual exam content or reuse permission."""
import argparse
import json
import os
from pathlib import Path

from upload_reviewed_curriculum_s3 import ROOT, guard, save_metadata

DBE = "https://www.education.gov.za/Curriculum/NationalSeniorCertificate(NSC)Examinations/NSCPastExaminationpapers.aspx"
IEB = "https://www.ieb.co.za/assessment/high-schools/national-senior-certificate/nsc-past-papers"
IEB_MAY = "https://www.ieb.co.za/assessment/high-schools/national-senior-certificate/ieb-nsc-may-examinations"
DHET = "https://www.dhet.gov.za/SitePages/NOLS.aspx"


def requested_year(curriculum, year):
    if curriculum == "caps":
        midyear = "listed on DBE archive" if year in (2018, 2019, 2021, 2022, 2023, 2024, 2025) else (
            "Senior Certificate archive listed; verify equivalence, never substitute as NSC" if year in (2016, 2017) else
            "2020 combined November archive listed" if year == 2020 else "not listed on checked index")
        return {"year": year, "november": "verify exact paper and memo",
                "may_june": midyear, "supplementary": "check actual sitting, including February/March in earlier years",
                "source": DBE, "approved_pairs": []}
    if curriculum == "ieb":
        return {"year": year, "november": "request official papers and memos", "may": "confirm availability directly with IEB",
                "source": IEB, "midyear_source": IEB_MAY, "approved_pairs": []}
    return {"year": year, "november": "verify actual NC(V) sitting",
            "may_june": "verify whether applicable to this level, subject and year",
            "supplementary": "verify actual DHET sitting and labels",
            "source": DHET, "approved_pairs": []}


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--plan", action="store_true")
    p.add_argument("--report", type=Path, required=True)
    args = p.parse_args()
    scopes = json.loads((ROOT / "backend/content/exam_preparation_catalog.json").read_text())["scopes"]
    report = {"scopes": len(scopes), "topic_registers_expected": sum(map(len, scopes.values())),
              "topic_registers_saved": 0, "years": list(range(2015, 2026)),
              "question_pdfs_uploaded": 0, "memoranda_uploaded": 0, "approved_pairs": 0}
    mapping = json.loads((ROOT / "docs/curriculum/exam-reference-mapping-2025-may-june-p1.json").read_text())
    if mapping["scope"] != "caps/grade-12/mathematics/en" or mapping["approved_for_ai"] is not False or mapping["commercial_reuse_cleared"] is not False:
        raise ValueError("Reference-only mapping required")
    if sum(row["marks"] for row in mapping["topics"]) != 150:
        raise ValueError("Paper mapping marks do not reconcile")
    report["mapped_question_references"] = 0
    sessions = json.loads((ROOT / "docs/curriculum/dbe-exam-session-links-2015-2025.json").read_text())
    if sessions["approved_for_ai"] is not False or len(sessions["sessions"]) != 24:
        raise ValueError("Expected reference-only official session links")
    report["official_dbe_session_links_saved"] = 0
    if not args.plan:
        client = guard(os.environ["AMARIS_MATH_CURRICULUM_BUCKET"])
        bucket = os.environ["AMARIS_MATH_CURRICULUM_BUCKET"]
        for scope, topics in scopes.items():
            curriculum = scope.split("/")[0]
            years = [requested_year(curriculum, year) for year in range(2015, 2026)]
            for topic in topics:
                save_metadata(client, bucket, f"curriculum/v1/{scope}/topics/{topic['id']}/exam-preparation/acquisition-register", {
                    "schema_version": 1, "scope": scope, "topic": topic, "requested_years": years,
                    "status": "reference-only: verify the exact grade/level, source, topic, rights and corresponding memorandum",
                    "approved_for_students": False, "approved_for_ai": False,
                    "notes": "Question numbers are original locators, not classification rules. Lower grades require their own verified grade-specific papers. No exam files or availability inferred."})
                report["topic_registers_saved"] += 1
        for item in mapping["topics"]:
            prefix = f"curriculum/v1/{mapping['scope']}/topics/{item['topic']}/exam-preparation/source-references/2025/may-june/paper-1"
            save_metadata(client, bucket, prefix, {
                **{k: v for k, v in mapping.items() if k != "topics"}, **item,
                "question_paper_page_url": mapping["question_paper_url"] + "#page=" + str(item["page"]),
                "approved_for_students": False, "contains_exam_text": False})
            report["mapped_question_references"] += 1
        for session in sessions["sessions"]:
            save_metadata(client, bucket, f"curriculum/v1/caps/grade-12/exam-source-index/{session['year']}/{session['sitting']}", {**session, "source_index": sessions["source_index"], "authority": "DBE", "approved_for_ai": False, "commercial_reuse_cleared": False})
            report["official_dbe_session_links_saved"] += 1
        save_metadata(client, bucket, "curriculum/v1/academic-review/exam-preparation-register-inventory", report)
    args.report.write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps(report))


if __name__ == "__main__":
    main()
