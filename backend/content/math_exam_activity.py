"""Reviewed S3 exam activities. No synthetic or cross-grade fallback."""

import json
import os
import re
from random import Random

from .math_required_curriculum import HASH, SLUG, CurriculumUnavailable, _read_manifest, verify_excerpt

SCOPE = re.compile(
    r"(?:(caps|ieb)/grade-([789]|1[012])|(ncv)/level-([234]))/(mathematics|mathematical-literacy)/en/([a-z0-9][a-z0-9-]{0,31})\Z"
)
TRACKS = tuple(
    f"{curr}-{subject}" for curr in ("caps", "ieb", "ncv") for subject in ("mathematics", "mathematical-literacy")
)


def _hashes():
    try:
        values = json.loads(os.environ.get("AMARIS_MATH_ACTIVITY_ARCHIVE_HASHES", "{}"))
        if not isinstance(values, dict):
            raise ValueError
        return {
            key: value
            for key, value in values.items()
            if SCOPE.fullmatch(key) and isinstance(value, str) and HASH.fullmatch(value)
        }
    except (TypeError, ValueError):
        return {}


def options():
    result: dict[str, dict[str, list[str]]] = {}
    for key in sorted(_hashes()):
        match = SCOPE.fullmatch(key)
        if match is None:
            continue
        curriculum, grade, ncv, level, subject, topic = match.groups()
        curriculum, grade = (ncv, level) if ncv else (curriculum, grade)
        if curriculum != "ncv" and int(grade) < 10 and subject != "mathematics":
            continue
        result.setdefault(f"{curriculum}-{subject}", {}).setdefault(grade, []).append(topic)
    return result


def _scope(track, level, topic):
    if track not in TRACKS:
        raise CurriculumUnavailable("No approved past-paper activity for this curriculum")
    curriculum, subject = track.split("-", 1)
    key = (
        f"ncv/level-{level}/{subject}/en/{topic}"
        if curriculum == "ncv"
        else f"{curriculum}/grade-{level}/{subject}/en/{topic}"
    )
    if not SCOPE.fullmatch(key) or (curriculum != "ncv" and int(level) < 10 and subject != "mathematics"):
        raise CurriculumUnavailable("Invalid activity scope")
    return key


def load_pairs(client, track, level, topic):
    scope = _scope(track, level, topic)
    try:
        bucket = os.environ["AMARIS_MATH_CURRICULUM_BUCKET"]
        digest = _hashes()[scope]
        course, slug = scope.rsplit("/", 1)
        prefix = f"curriculum/v1/{course}/topics/{slug}/"
        archive = _read_manifest(client, bucket, prefix + "activity-archive.json", digest)
        if archive["schema_version"] != 1 or archive["scope"] != scope:
            raise ValueError("Activity scope mismatch")
        pairs = archive["pairs"]
        if not isinstance(pairs, list) or not 5 <= len(pairs) <= 100:
            raise ValueError("Five reviewed items required")
        records, seen, identities = [], set(), set()
        for pair in pairs:
            year, paper, memo = pair["year"], pair["question"], pair["memorandum"]
            if type(year) is not int or not 2015 <= year <= 2025:
                raise ValueError("Invalid examination year")
            # Pair identity includes sitting, paper number and official question locator.
            identity = tuple(pair[k] for k in ("year", "sitting", "paper_number", "question_number"))
            paper_number = pair["paper_number"]
            valid_paper = (type(paper_number) is int and paper_number in (1, 2)) or (
                track.startswith("ncv-") and level in ("3", "4") and paper_number in ("X", "Y")
            )
            if (
                pair["sitting"]
                not in (
                    "main",
                    "supplementary",
                    "november",
                    "oct-nov",
                    "may-june",
                    "may",
                    "june",
                    "feb-march",
                    "february",
                    "march",
                    "april",
                    "other",
                )
                or not valid_paper
                or not isinstance(pair["question_number"], str)
                or not re.fullmatch(r"[0-9]{1,2}(?:\.[0-9]{1,2}){0,3}", pair["question_number"])
                or identity in identities
            ):
                raise ValueError("Invalid or repeated examination identity")
            identities.add(identity)
            for kind, ref in (("exam-paper", paper), ("memorandum", memo)):
                if (
                    ref["kind"] != kind
                    or ref.get("year") != year
                    or ref["approved_for_ai"] is not True
                    or not SLUG.fullmatch(ref["id"])
                    or ref["id"] in seen
                    or not HASH.fullmatch(ref["sha256"])
                    or not SLUG.fullmatch(ref["pair_id"])
                    or not ref["object_key"].startswith(prefix + kind + f"/{year}/")
                    or any(part in ("", ".", "..") for part in ref["object_key"].split("/"))
                    or not all(
                        isinstance(ref[k], str) and 0 < len(ref[k].strip()) <= limit
                        for k, limit in (("title", 240), ("locator", 160), ("rights", 500), ("excerpt", 2200))
                    )
                    or (track.startswith("ieb-") and ref.get("authority") != "IEB")
                    or (track.startswith("ncv-") and ref.get("authority") != "DHET")
                ):
                    raise ValueError("Invalid exam evidence")
                seen.add(ref["id"])
                verify_excerpt(client, bucket, ref)
            if paper["pair_id"] != memo["pair_id"]:
                raise ValueError("Question and memorandum mismatch")
            question = paper["excerpt"]
            # Only reviewer-curated exact one-mark integer-answer items fit the
            # existing OCR grader. Never guess or convert an unsupported rubric.
            marking = json.loads(memo["excerpt"])
            if (
                marking["question_number"] != pair["question_number"]
                or marking["paper_number"] != pair["paper_number"]
                or marking["year"] != year
                or marking["sitting"] != pair["sitting"]
                or marking["marks"] != 1
                or type(marking["answer"]) is not int
                or abs(marking["answer"]) > 1_000_000_000
                or not 1 <= len(question) <= 240
                or not isinstance(marking["steps"], list)
                or not 1 <= len(marking["steps"]) <= 3
                or not all(isinstance(step, str) and 0 < len(step.strip()) <= 200 for step in marking["steps"])
            ):
                raise ValueError("Unsupported or incomplete reviewed memorandum")
            records.append(
                {
                    "question": question,
                    "answer": marking["answer"],
                    "steps": marking["steps"],
                    "provenance": {
                        "scope": scope,
                        "archive_sha256": digest,
                        "year": year,
                        "sitting": pair["sitting"],
                        "paper_number": pair["paper_number"],
                        "question_number": pair["question_number"],
                        "pair_id": paper["pair_id"],
                        "paper_id": paper["id"],
                        "paper_sha256": paper["sha256"],
                        "paper_title": paper["title"],
                        "memo_id": memo["id"],
                        "memo_sha256": memo["sha256"],
                        "memo_title": memo["title"],
                    },
                }
            )
        if len({r["provenance"]["pair_id"] for r in records}) != len(records):
            raise ValueError("Repeated pair identifier")
        return records
    except Exception as exc:
        raise CurriculumUnavailable("Approved matched examination questions unavailable") from exc


def issue(client, track, level, topic, attempt, excluded=()):
    candidates = [
        row for row in load_pairs(client, track, level, topic) if row["provenance"]["pair_id"] not in set(excluded)
    ]
    if len(candidates) < 5:
        raise CurriculumUnavailable("Not enough fresh reviewed exam questions")
    return [{"number": i, **row} for i, row in enumerate(Random(attempt.int).sample(candidates, 5), 1)]


def verify_issued(client, activity):
    approved = {
        row["provenance"]["pair_id"]: row for row in load_pairs(client, activity.track, activity.level, activity.topic)
    }
    if not isinstance(activity.rubric, list) or len(activity.rubric) != 5 or activity.possible_marks != 5:
        raise CurriculumUnavailable("Invalid issued examination rubric")
    seen = set()
    for number, row in enumerate(activity.rubric, 1):
        try:
            pair = row["provenance"]["pair_id"]
            if pair in seen or row != {"number": number, **approved[pair]}:
                raise ValueError
            seen.add(pair)
        except (KeyError, TypeError, ValueError) as exc:
            raise CurriculumUnavailable("Issued question or memorandum changed") from exc
    return True
