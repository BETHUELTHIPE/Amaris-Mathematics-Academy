"""Candidate topic folders and study plans; no unapproved active release."""
import argparse
import json
import os
import re
from pathlib import Path
from tempfile import TemporaryDirectory

from archive_ncv_academic_crosswalk import plan, school_plan, section_numbers
from index_curriculum_epubs import extract, read_original
from upload_reviewed_curriculum_s3 import ROOT, guard, save_metadata

POLICY = ROOT / "docs/curriculum/fortnight-mastery-policy.json"
ALIASES = {
    "trigonometric ratios": "trigonometry", "two-dimensional trigonometry": "trigonometry",
    "trig identities and equations": "trigonometry", "sine, cosine and area rules": "trigonometry",
    "data collection and summary": "data-handling", "data representation and analysis": "data-handling",
    "financial documents and tariffs": "finance", "budgets, interest, tax and banking": "finance",
    "measurement and conversions": "measurement", "perimeter and area": "measurement",
    "maps and scale": "maps-plans-and-scale", "plans and models": "maps-plans-and-scale",
    "measurement revision": "measurement",
}


def slug(title):
    return re.sub(r"[^a-z0-9]+", "-", title.casefold()).strip("-")


def canonical(title):
    return ALIASES.get(title.casefold(), slug(title))


def plans():
    policy = json.loads(POLICY.read_text())
    _, ncv = plan()
    _, school = school_plan()
    rows = [(r, b, g["subject_guideline_url"]) for r, g, b in ncv]
    rows.extend((r, b, r["policy"]) for r, b in school)
    if policy["days"] != 14 or policy["video_max_seconds"] != 900:
        raise ValueError("Invalid study policy")
    if len(policy["sessions"]) != 10 or len(set(policy["study_days"])) != 10:
        raise ValueError("Invalid study schedule")
    outputs = []
    for row, book, guide in rows:
        scope = row["scope"]
        if not book["object_key"].startswith("curriculum/v1/" + scope + "/textbooks/"):
            raise ValueError("Cross-scope source")
        groups, sequence = {}, []
        for i, topic in enumerate(row["topics"], 1):
            title = topic["topic"]
            ident = canonical(title)
            if not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,99}", ident) or topic["approved_for_ai"] is not False:
                raise ValueError("Invalid topic identity or candidate status")
            complex_topic = (row["subject"] == "mathematics" and any(word in title.casefold() for word in
                              ("calculus", "derivative", "integral", "complex", "trig", "geometry", "functions", "sequences", "series", "algebra", "inequalities")))
            daily = policy["minutes"]["complex"] if complex_topic else policy["minutes"][row["subject"]]
            block = {"sequence": i, "title": title, "topic_id": ident, "official_term": topic.get("term"),
                     "days": 14, "study_minutes_per_day": daily, "core_study_hours": daily*10/60,
                     "sessions": [{**s, "minutes": daily} for s in policy["sessions"]],
                     "sections": topic.get("sections", []), "chapters": topic.get("chapters", []),
                     "coverage_status": topic.get("status", "chapter-mapping-candidate"),
                     "overlap": topic.get("overlap"), "gap": topic.get("gap"),
                     "approved_for_ai": False}
            groups.setdefault(ident, []).append(block)
            sequence.append({"sequence": i, "topic_id": ident, "title": title, "official_term": topic.get("term")})
        outputs.append((row, book, guide, groups, sequence))
    return policy, outputs


def matching_sections(parsed, blocks):
    """Exact numbered headings only; no fuzzy or cross-chapter assumptions."""
    wanted, chapters = set(), set()
    for block in blocks:
        for spec in block["sections"]:
            wanted.update(section_numbers(spec))
        chapters.update(block["chapters"])
    records = []
    for rec in parsed["records"]:
        heading = rec["heading"]
        match = re.match(r"^\s*(?:section\s+|chapter\s+)?(\d+)(?:\.(\d+))?\b", heading, re.I)
        if not match:
            continue
        chapter, section = match.groups()
        if (section and f"{chapter}.{section}" in wanted) or (int(chapter) in chapters):
            records.append(rec)
    return records


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--plan", action="store_true")
    p.add_argument("--report", type=Path, required=True)
    args = p.parse_args()
    policy, outputs = plans()
    report = {"scopes": len(outputs), "planned_topic_folders": sum(len(g) for _,_,_,g,_ in outputs),
              "planned_blocks": sum(len(s) for _,_,_,_,s in outputs),
              "verified_originals": 0, "topic_folders_saved": 0,
              "sequence_indexes_saved": 0, "candidate_records": 0,
              "topics_without_numbered_matches": 0, "approved_topics": 0,
              "exam_pairs_uploaded": 0, "release_activated": False}
    if not args.plan:
        bucket = os.environ["AMARIS_MATH_CURRICULUM_BUCKET"]
        client = guard(bucket)
        parsed_by_digest = {}
        with TemporaryDirectory() as folder:
            for row, book, guide, groups, sequence in outputs:
                original = Path(folder) / "source.epub"
                read_original(client, bucket, book, original)
                digest = book["expected_sha256"]
                if digest not in parsed_by_digest:
                    parsed_by_digest[digest] = extract(original)
                parsed = parsed_by_digest[digest]
                report["verified_originals"] += 1
                base = "curriculum/v1/" + row["scope"]
                indexes = {}
                for ident, blocks in groups.items():
                    prefix = base + "/topics/" + ident
                    records = matching_sections(parsed, blocks)
                    segments = []
                    source = {"source_key": book["object_key"], "sha256": digest,
                              "title": parsed["title"], "embedded_creators": parsed["embedded_creators"],
                              "publisher": book["publisher"], "license": book["license"],
                              "license_url": book["license_url"], "source_url": book["asset"],
                              "changes": "Extracted text, grouped by candidate numbered chapter/section matches."}
                    for start in range(0, len(records), 250):
                        segments.append(save_metadata(client, bucket, prefix + "/candidate-textbook",
                            {"scope": row["scope"], "topic_id": ident, "source": source,
                             "records": records[start:start+250], "approved_for_ai": False}))
                    report["candidate_records"] += len(records)
                    report["topics_without_numbered_matches"] += not records
                    indexes[ident] = save_metadata(client, bucket, prefix + "/study-plan",
                        {"schema_version": 1, "scope": row["scope"], "topic_id": ident,
                         "blocks": blocks, "policy": guide, "study_policy": policy,
                         "source": source, "candidate_segments": segments,
                         "exam_pairs": [], "assessment_status": "pending approved exam acquisition",
                         "review_required": True, "approved_for_ai": False,
                         "release_activated": False})
                    report["topic_folders_saved"] += 1
                save_metadata(client, bucket, base + "/study-sequence",
                    {"schema_version": 1, "scope": row["scope"], "sequence": sequence,
                     "topic_indexes": indexes, "official_order_status": "candidate crosswalk; verify current syllabus",
                     "approved_for_ai": False, "release_activated": False})
                report["sequence_indexes_saved"] += 1
        save_metadata(client, bucket, "curriculum/v1/academic-review/fortnight-mastery-inventory", report)
    args.report.write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps(report))


if __name__ == "__main__":
    main()
