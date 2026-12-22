"""Required, release-pinned S3 curriculum context for the paid tutor.

Only reviewed, rights-cleared excerpts are served. This reader never searches
the private student vault or follows URLs/keys supplied by a student.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
from typing import Any

MAX_MANIFEST = 8 * 1024 * 1024
HASH = re.compile(r"[0-9a-f]{64}\Z")
SLUG = re.compile(r"[a-z0-9][a-z0-9-]{0,99}\Z")
KINDS = {"policy", "assessment-guideline", "textbook", "exam-paper", "memorandum"}


class CurriculumUnavailable(Exception):
    pass


def _normalize(value):
    return " ".join(value.casefold().split())


def _read_manifest(client, bucket, key, digest):
    if not isinstance(digest, str) or not HASH.fullmatch(digest):
        raise CurriculumUnavailable("No reviewed release configured")
    response = client.get_object(Bucket=bucket, Key=key)
    body = response["Body"]
    try:
        if not 0 < response["ContentLength"] <= MAX_MANIFEST:
            raise CurriculumUnavailable("Invalid manifest size")
        raw = body.read(MAX_MANIFEST + 1)
    finally:
        body.close()
    if len(raw) != response["ContentLength"] or hashlib.sha256(raw).hexdigest() != digest:
        raise CurriculumUnavailable("Curriculum release checksum mismatch")
    return json.loads(raw)


def verify_excerpt(client, bucket, ref):
    """The manifest is an index, not sufficient evidence by itself.

    A separate immutable reviewed JSON object must contain the same excerpt
    and attribution. The digest pins its exact bytes, not just its filename.
    """
    key = ref["object_key"]
    if not key.endswith(".json"):
        raise CurriculumUnavailable("Reviewed evidence object required")
    evidence = _read_manifest(client, bucket, key, ref["sha256"])
    if not isinstance(evidence, dict) or evidence.get("schema_version") != 1:
        raise CurriculumUnavailable("Invalid reviewed evidence")
    for field in ("id", "kind", "title", "locator", "rights", "excerpt", "approved_for_ai"):
        if evidence.get(field) != ref[field]:
            raise CurriculumUnavailable("Evidence differs from approved index")
    for field in ("authority", "year", "pair_id"):
        if evidence.get(field) != ref.get(field):
            raise CurriculumUnavailable("Evidence attribution mismatch")
    return evidence["excerpt"]


def required_context(client, *, grade, subject, language, topic, curriculum="caps"):
    """Return exact-scope reviewed sources and ordered syllabus metadata.

    Manifest hashes are deployment-owned configuration, never request input.
    No default subject, grade, language, fuzzy topic match or generic AI fallback.
    """
    if subject not in {"mathematics", "mathematical-literacy"} or language not in {"en", "af"}:
        raise CurriculumUnavailable("Unsupported curriculum scope")
    if curriculum == "ncv":
        if type(grade) is not int or grade not in (2, 3, 4):
            raise CurriculumUnavailable("Unsupported NC(V) level")
        scope = f"ncv/level-{grade}/{subject}/{language}"
    elif curriculum in {"caps", "ieb"}:
        if type(grade) is not int or grade not in range(7, 13) or (grade < 10 and subject != "mathematics"):
            raise CurriculumUnavailable("Unsupported curriculum scope")
        scope = f"{curriculum}/grade-{grade}/{subject}/{language}"
    else:
        raise CurriculumUnavailable("Unsupported curriculum")
    try:
        bucket = os.environ["AMARIS_MATH_CURRICULUM_BUCKET"].strip()
        hashes = json.loads(os.environ["AMARIS_MATH_CURRICULUM_MANIFEST_HASHES"])
        if not bucket or not isinstance(hashes, dict):
            raise CurriculumUnavailable("No reviewed release configured")
        prefix = f"curriculum/v1/{scope}/"
        digest = hashes[scope]
        data = _read_manifest(client, bucket, prefix + "manifest.json", digest)
        if data["schema_version"] != 1 or data["scope"] != scope:
            raise CurriculumUnavailable("Incorrect curriculum scope")
        if type(data["academic_year"]) is not int or not 2000 <= data["academic_year"] <= 2100:
            raise CurriculumUnavailable("Invalid teaching-plan year")
        topics = data["topics"]
        if not isinstance(topics, list) or not topics or len(topics) > 150:
            raise CurriculumUnavailable("Invalid curriculum sequence")
        names: set[str] = set()
        ids: set[str] = set()
        selected = None
        previous = (0, 0)
        for position, row in enumerate(topics, start=1):
            if curriculum == "ncv":
                term, week = row.get("term"), row.get("week")
                order = (row["sequence"], 0)
                scheduled = (term is None and week is None) or (
                    type(term) is int and type(week) is int and 1 <= term <= 4 and 1 <= week <= 13
                )
                valid_order = type(row["sequence"]) is int and order > previous
            else:
                term, week = row["term"], row["week"]
                order = (term, week)
                scheduled = type(term) is int and type(week) is int and 1 <= term <= 4 and 1 <= week <= 13
                valid_order = order >= previous
            if (
                row["sequence"] != position
                or not scheduled
                or not valid_order
                or not SLUG.fullmatch(row["id"])
                or row["id"] in ids
            ):
                raise CurriculumUnavailable("Invalid curriculum sequence")
            previous = order
            ids.add(row["id"])
            labels = {_normalize(value) for value in [row["id"], row["title"], *row.get("aliases", [])]}
            if "" in labels or names & labels:
                raise CurriculumUnavailable("Ambiguous curriculum topic")
            names.update(labels)
            if _normalize(topic) in labels:
                selected = row
        if selected is None:
            raise CurriculumUnavailable("No approved topic match")
        refs = selected["references"]
        if not isinstance(refs, list) or not 2 <= len(refs) <= 12:
            raise CurriculumUnavailable("No approved references")
        required = {"policy", "textbook"}
        if curriculum == "ieb" and grade >= 10:
            required.add("assessment-guideline")
        pairs: dict[Any, Any] = {}
        found, source_ids, results = set(), set(), []
        for ref in refs:
            kind = ref["kind"]
            key = ref["object_key"]
            expected = prefix + (
                "policy/" if kind in {"policy", "assessment-guideline"} else f"topics/{selected['id']}/{kind}/"
            )
            if (
                kind not in KINDS
                or not isinstance(key, str)
                or not key.startswith(expected)
                or any(part in {"", ".", ".."} for part in key.split("/"))
                or ref["approved_for_ai"] is not True
                or not HASH.fullmatch(ref["sha256"])
                or not SLUG.fullmatch(ref["id"])
                or ref["id"] in source_ids
                or not all(
                    isinstance(ref[field], str) and 0 < len(ref[field].strip()) <= limit
                    for field, limit in (("title", 240), ("locator", 160), ("rights", 500), ("excerpt", 2200))
                )
            ):
                raise CurriculumUnavailable("Unapproved or invalid reference")
            if (
                curriculum == "ieb"
                and kind in {"assessment-guideline", "exam-paper", "memorandum"}
                and ref.get("authority") != "IEB"
            ):
                raise CurriculumUnavailable("IEB-issued evidence required")
            if (
                curriculum == "ncv"
                and kind in {"policy", "assessment-guideline", "exam-paper", "memorandum"}
                and ref.get("authority") != "DHET"
            ):
                raise CurriculumUnavailable("DHET-issued NC(V) evidence required")
            verify_excerpt(client, bucket, ref)
            source_ids.add(ref["id"])
            found.add(kind)
            if kind in {"exam-paper", "memorandum"}:
                pair = ref["pair_id"]
                if not SLUG.fullmatch(pair):
                    raise CurriculumUnavailable("Invalid examination pair")
                kinds = pairs.setdefault(pair, set())
                if kind in kinds:
                    raise CurriculumUnavailable("Duplicate examination pair member")
                kinds.add(kind)
            results.append(
                {field: ref[field] for field in ("id", "kind", "title", "locator", "rights", "excerpt", "sha256")}
            )
        if not required <= found or any(kinds != {"exam-paper", "memorandum"} for kinds in pairs.values()):
            raise CurriculumUnavailable("Required curriculum sources are incomplete")
        return {
            "scope": scope,
            "academic_year": data["academic_year"],
            "release_sha256": digest,
            "topic": {
                field: selected[field]
                for field in (
                    ("id", "title", "sequence") if curriculum == "ncv" else ("id", "title", "term", "week", "sequence")
                )
            },
            "references": results,
        }
    except CurriculumUnavailable:
        raise
    except Exception as exc:
        # Do not expose S3 keys, provider exceptions, or private data to learners.
        raise CurriculumUnavailable("Approved curriculum unavailable") from exc
