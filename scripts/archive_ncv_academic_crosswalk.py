"""Archive academic crosswalk review, never publish a teaching manifest."""
import argparse
import json
import os
import re
from pathlib import Path
from tempfile import TemporaryDirectory

from index_curriculum_epubs import extract, read_original
from archive_ieb_curriculum_s3 import plan as ieb_plan
from upload_reviewed_curriculum_s3 import ROOT, guard, inventory, save_metadata

CROSSWALK = ROOT / "docs/curriculum/ncv-textbook-crosswalk-20261214.json"
SYLLABUS = ROOT / "docs/curriculum/ncv-topic-sequences.json"
SCHOOL = ROOT / "docs/curriculum/school-textbook-crosswalk-20261214.json"


def section_numbers(spec):
    m = re.fullmatch(r"(\d+)\.(\d+)(?:–(\d+)\.(\d+))?", spec)
    if not m:
        raise ValueError("Invalid section reference")
    chapter, first = map(int, m.groups()[:2])
    last_chapter, last = m.groups()[2:]
    if last_chapter is not None and (int(last_chapter) != chapter or int(last) < first):
        raise ValueError("Unexpected cross-chapter section span")
    return {f"{chapter}.{n}" for n in range(first, int(last or first)+1)}


def plan():
    data = json.loads(CROSSWALK.read_text())
    policy = json.loads(SYLLABUS.read_text())
    books, _ = inventory()
    book_lookup = {row["id"]: row for row in books}
    guide_lookup = {(row["level"], row["subject"]): row for row in policy["scopes"]}
    if data["approved_for_ai"] is not False or len(data["scopes"]) != 6:
        raise ValueError("Candidate review only")
    scopes = []
    seen = set()
    for row in data["scopes"]:
        level, subject = row["level"], row["subject"]
        scope = f"ncv/level-{level}/{subject}/en"
        if scope in seen or row["scope"] != scope:
            raise ValueError("Invalid crosswalk scope")
        seen.add(scope)
        book = book_lookup[row["book_id"]]
        if (book["curriculum"] != "ncv" or book["level"] != level or book["subject"].replace("_", "-") != subject
                or book["language"] != "en" or book["license"] != "CC-BY-3.0" or book["format"] != "epub"):
            raise ValueError("Wrong source edition")
        guide = guide_lookup[level, subject]
        if [t["topic"] for t in row["topics"]] != guide["topics"]:
            raise ValueError("Official topic order mismatch")
        for pos, topic in enumerate(row["topics"], 1):
            if topic["sequence"] != pos or topic["approved_for_ai"] is not False or topic["status"] not in ("partial", "missing"):
                raise ValueError("Unreviewed release attempt")
            if bool(topic["sections"]) != (topic["status"] == "partial"):
                raise ValueError("Inconsistent coverage")
            for section in topic["sections"]:
                section_numbers(section)
        scopes.append((row, guide, book))
    if sum(len(row["topics"]) for row, _, _ in scopes) != 31:
        raise ValueError("Incomplete topic crosswalk")
    return data, scopes


def school_plan():
    document = json.loads(SCHOOL.read_text())
    originals, _ = inventory()
    _, ieb = ieb_plan()
    lookup = {(row['curriculum'], row['id']): row for row in originals + ieb}
    if document['approved_for_ai'] is not False or len(document['scopes']) != 8:
        raise ValueError('Expected eight separate school candidate scopes')
    results = []
    for row in document['scopes']:
        book = lookup[row['curriculum'], row['book_id']]
        scope = book['object_key'].split('/textbooks/', 1)[0].removeprefix('curriculum/v1/')
        if row['scope'] != scope or book['license'] != 'CC-BY-3.0' or book['format'] != 'epub' or row['approved_for_ai'] is not False:
            raise ValueError('School crosswalk source mismatch')
        if any(t['approved_for_ai'] is not False or (row['curriculum'] == 'ieb' and t['term'] is not None) for t in row['topics']):
            raise ValueError('School crosswalk release or IEB timetable invalid')
        results.append((row, book))
    if len({row['scope'] for row, _ in results}) != len(results):
        raise ValueError('Duplicate school scope')
    return document, results


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--plan", action="store_true")
    p.add_argument("--report", type=Path, required=True)
    args = p.parse_args()
    data, scopes = plan()
    school, school_scopes = school_plan()
    report = {"scopes": len(scopes), "topics": 31, "partial": 29, "missing": 2,
              "online_sample_reviews": len(data["review_samples"]), "verified_s3_originals": 0,
              "stored_scope_crosswalks": 0, "school_scopes": len(school_scopes),
              "school_crosswalks_saved": 0, "matched_numbered_sections": 0,
              "unmatched_numbered_sections": 0, "release_activated": False}
    if not args.plan:
        bucket = os.environ["AMARIS_MATH_CURRICULUM_BUCKET"]
        client = guard(bucket)
        with TemporaryDirectory() as folder:
            for row, guide, book in scopes:
                path = Path(folder) / "review.epub"
                read_original(client, bucket, book, path)
                parsed = extract(path)
                report["verified_s3_originals"] += 1
                heading_index = {}
                for item in parsed["records"]:
                    match = re.match(r"^\s*(?:section\s+)?(\d+\.\d+)\b", item["heading"], re.I)
                    if match:
                        number = match.group(1)
                        heading_index.setdefault(number, set()).add((item["heading"], item["resource"]))
                topics = []
                for topic in row["topics"]:
                    wanted = set().union(*(section_numbers(s) for s in topic["sections"]))
                    located = [{"section": n, "locations": [{"heading": h, "resource": p} for h, p in sorted(heading_index[n])]}
                               for n in sorted(wanted & heading_index.keys())]
                    missing = sorted(wanted - heading_index.keys())
                    report["matched_numbered_sections"] += len(located)
                    report["unmatched_numbered_sections"] += len(missing)
                    topics.append({**topic, "numbered_sections_matched": located,
                                   "numbered_sections_not_confirmed": missing})
                base = "curriculum/v1/" + row["scope"]
                save_metadata(client, bucket, base + "/academic-review/crosswalk", {
                    **row, "topics": topics, "schema_version": 1,
                    "subject_guideline_url": guide["subject_guideline_url"],
                    "assessment_index_url": guide["assessment_index_url"],
                    "source_key": book["object_key"], "source_sha256": book["expected_sha256"],
                    "source_title": parsed["title"], "license": book["license"],
                    "review_samples": [s for s in data["review_samples"] if s["scope"] == row["scope"]],
                    "sample_scope": "public online edition; not a full archived excerpt audit",
                    "approved_for_ai": False, "release_activated": False})
                report["stored_scope_crosswalks"] += 1
            for row, book in school_scopes:
                path = Path(folder) / "school.epub"
                read_original(client, bucket, book, path)
                parsed = extract(path)
                save_metadata(client, bucket, "curriculum/v1/" + row["scope"] + "/academic-review/crosswalk", {
                    **row, "schema_version": 1, "source_key": book["object_key"],
                    "source_sha256": book["expected_sha256"], "source_title": parsed["title"],
                    "source_license": book["license"], "chapter_mapping_status": "public publisher TOC crosswalk, exact archived sections pending individual review",
                    "ieb_sag": school["ieb_sag"] if row["curriculum"] == "ieb" else None,
                    "schedule_note": school["ieb_note"] if row["curriculum"] == "ieb" else school["source_note"],
                    "approved_for_ai": False, "release_activated": False})
                report["school_crosswalks_saved"] += 1
        save_metadata(client, bucket, "curriculum/v1/ncv/academic-review/inventory", report)
    args.report.write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps(report))


if __name__ == "__main__":
    main()
