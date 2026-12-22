"""Read-only, paid exam preparation. No AI provider dependency or invented papers."""

import json
import os
import re
from pathlib import Path

from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.response import Response

from .math_required_curriculum import HASH, SLUG, _read_manifest
from .math_student_scope import require_matching_scope
from .math_tutor_vault import s3
from .math_tutor_views import Unavailable, paid_access
from .student_views import StudentAPIView

SITTINGS = (
    "november",
    "oct-nov",
    "may-june",
    "may",
    "june",
    "feb-march",
    "supplementary",
    "february",
    "march",
    "april",
    "other",
)
DIRECTORY = json.loads(Path(__file__).with_name("exam_preparation_catalog.json").read_text())["scopes"]
AUTHORITY = {"caps": "DBE", "ieb": "IEB", "ncv": "DHET"}
QUESTION = re.compile(r"[1-9][0-9]?(?:\.[0-9]{1,2}){0,4}(?:\([a-zivx]{1,5}\))?")
PAGE_SIZE = 10


class ExamQuery(serializers.Serializer):
    curriculum = serializers.ChoiceField(choices=("caps", "ieb", "ncv"))
    level = serializers.IntegerField(min_value=2, max_value=12)
    subject = serializers.ChoiceField(choices=("mathematics", "mathematical-literacy"))
    language = serializers.ChoiceField(choices=("en", "af"), default="en")
    topic = serializers.RegexField(SLUG, required=False, max_length=100)
    year = serializers.IntegerField(min_value=2015, max_value=2025, required=False)
    sitting = serializers.ChoiceField(choices=SITTINGS, required=False)
    paper = serializers.ChoiceField(choices=("1", "2", "X", "Y"), required=False)
    page = serializers.IntegerField(min_value=1, max_value=1000, default=1)
    memo = serializers.RegexField(HASH, required=False, max_length=64)

    def validate(self, data):
        n, curriculum = data["level"], data["curriculum"]
        if (curriculum == "ncv" and n not in (2, 3, 4)) or (
            curriculum != "ncv" and (n not in range(7, 13) or (n < 10 and data["subject"] != "mathematics"))
        ):
            raise serializers.ValidationError("Choose a valid curriculum, grade or NC(V) level and subject.")
        if data.get("memo") and not data.get("topic"):
            raise serializers.ValidationError("Select a topic.")
        return data


def scope_of(data):
    kind = "level" if data["curriculum"] == "ncv" else "grade"
    return f'{data["curriculum"]}/{kind}-{data["level"]}/{data["subject"]}/{data["language"]}'


def releases():
    """Deployment-owned SHA pins; never accept arbitrary client S3 keys."""
    raw = json.loads(os.environ.get("AMARIS_EXAM_PREPARATION_HASHES", "{}"))
    if not isinstance(raw, dict):
        raise ValueError("Invalid exam release")
    return raw


def topic_directory(scope, pins):
    topics = {row["id"]: dict(row) for row in DIRECTORY.get(scope, [])}
    for key, digest in pins.items():
        if isinstance(key, str) and key.startswith(scope + "/"):
            ident = key.removeprefix(scope + "/")
            if SLUG.fullmatch(ident) and isinstance(digest, str) and HASH.fullmatch(digest):
                topics.setdefault(ident, {"id": ident, "title": ident.replace("-", " ").title()})
    return [
        {
            **row,
            "release_configured": isinstance(pins.get(scope + "/" + ident), str)
            and bool(HASH.fullmatch(pins[scope + "/" + ident])),
        }
        for ident, row in topics.items()
    ]


def bounded_string(value, maximum):
    return isinstance(value, str) and 0 < len(value.strip()) <= maximum


def read_archive(client, bucket, scope, topic, digest):
    base = f"curriculum/v1/{scope}/topics/{topic}/exam-preparation/"
    obj = _read_manifest(client, bucket, base + "archive.json", digest)
    if obj["schema_version"] != 1 or obj["scope"] != scope or obj["topic"] != topic:
        raise ValueError("Archive scope mismatch")
    rows = obj["questions"]
    if not isinstance(rows, list) or len(rows) > 2000:
        raise ValueError("Invalid archive size")
    seen, identities = set(), set()
    for row in rows:
        identity = row["identity"]
        year, sitting, paper, number, series = (
            identity[k] for k in ("year", "sitting", "paper", "question_number", "exam_series")
        )
        if (
            type(year) is not int
            or not 2015 <= year <= 2025
            or sitting not in SITTINGS
            or paper not in ("1", "2", "X", "Y")
            or (paper in ("X", "Y") and not scope.startswith("ncv/"))
            or not isinstance(number, str)
            or not QUESTION.fullmatch(number)
            or not isinstance(series, str)
            or not SLUG.fullmatch(series)
            or set(identity) != {"year", "sitting", "paper", "question_number", "exam_series"}
        ):
            raise ValueError("Invalid examination identity")
        ident = (year, sitting, paper, number, series)
        pair_id = row["pair_id"]
        if not isinstance(pair_id, str) or not HASH.fullmatch(pair_id) or pair_id in seen or ident in identities:
            raise ValueError("Duplicate or invalid pair identity")
        seen.add(pair_id)
        identities.add(ident)
        if (
            row["approved_for_students"] is not True
            or row["self_contained"] is not True
            or row["commercial_reuse_cleared"] is not True
            or not bounded_string(row["rights"], 500)
            or row["authority"] != AUTHORITY[scope.split("/")[0]]
            or type(row["marks"]) is not int
            or not 1 <= row["marks"] <= 200
        ):
            raise ValueError("Unapproved examination material")
        for kind in ("question", "memorandum"):
            ref = row[kind]
            expected = f"{base}{year}/{sitting}/paper-{paper}/{series}/{pair_id}/{kind}.json"
            if ref["key"] != expected or not HASH.fullmatch(ref["sha256"]):
                raise ValueError("Invalid pair source")
    return rows


def read_member(client, bucket, scope, topic, row, kind):
    ref = row[kind]
    data = _read_manifest(client, bucket, ref["key"], ref["sha256"])
    expected = {
        "schema_version": 1,
        "scope": scope,
        "topic": topic,
        "pair_id": row["pair_id"],
        "identity": row["identity"],
        "kind": kind,
        "authority": row["authority"],
        "marks": row["marks"],
        "rights": row["rights"],
        "commercial_reuse_cleared": True,
        "approved_for_students": True,
    }
    if any(data.get(k) != v for k, v in expected.items()):
        raise ValueError("Question and memorandum provenance mismatch")
    if not bounded_string(data["title"], 240) or not bounded_string(data["locator"], 240):
        raise ValueError("Missing document attribution")
    if not bounded_string(data["text"], 16000):
        raise ValueError("Missing approved exam text")
    return {k: data[k] for k in ("title", "locator", "text")}


def response(data, status=200):
    return Response(data, status=status, headers={"Cache-Control": "private, no-store"})


@extend_schema(exclude=True)
class ExamPreparationView(StudentAPIView):
    def get(self, request):
        if not paid_access(self.student):
            raise PermissionDenied("My Exam Preparations requires a verified Amaris payment.")
        form = ExamQuery(data=request.query_params)
        form.is_valid(raise_exception=True)
        data = form.validated_data
        level_key = "ncv-level-" if data["curriculum"] == "ncv" else "grade-"
        require_matching_scope(self.student, data["curriculum"], f"{level_key}{data['level']}")
        scope = scope_of(data)
        topic = data.get("topic")
        try:
            pins = releases()
            directory = topic_directory(scope, pins)
            if not topic:
                return response(
                    {
                        "scope": scope,
                        "topics": directory,
                        "coverage": "candidate-topic-directory" if directory else "mapping-pending",
                    }
                )
            digest = pins.get(scope + "/" + topic)
            if not isinstance(digest, str) or not HASH.fullmatch(digest):
                if topic not in {row["id"] for row in directory}:
                    raise ValidationError("Choose a listed topic.")
                return response(
                    {
                        "scope": scope,
                        "topic": topic,
                        "questions": [],
                        "total": 0,
                        "page": 1,
                        "has_more": False,
                        "coverage": "awaiting-reviewed-pairs",
                    }
                )
            bucket = os.environ["AMARIS_MATH_CURRICULUM_BUCKET"].strip()
            if not bucket:
                raise ValueError("Private curriculum storage missing")
            client = s3()
            rows = read_archive(client, bucket, scope, topic, digest)
            if data.get("memo"):
                row = next((row for row in rows if row["pair_id"] == data["memo"]), None)
                if row is None:
                    raise ValidationError("Question not found in this topic.")
                # Verify both original source objects before exposing the exact memo.
                read_member(client, bucket, scope, topic, row, "question")
                memo = read_member(client, bucket, scope, topic, row, "memorandum")
                return response({"pair_id": row["pair_id"], "identity": row["identity"], "memorandum": memo})
            filters = {k: data[k] for k in ("year", "sitting", "paper") if k in data}
            rows = [row for row in rows if all(row["identity"][k] == v for k, v in filters.items())]
            rows.sort(
                key=lambda row: (
                    -row["identity"]["year"],
                    row["identity"]["sitting"],
                    row["identity"]["paper"],
                    row["identity"]["question_number"],
                    row["identity"]["exam_series"],
                )
            )
            start = (data["page"] - 1) * PAGE_SIZE
            questions = []
            for row in rows[start : start + PAGE_SIZE]:
                question = read_member(client, bucket, scope, topic, row, "question")
                read_member(client, bucket, scope, topic, row, "memorandum")
                questions.append(
                    {
                        "pair_id": row["pair_id"],
                        "identity": row["identity"],
                        "marks": row["marks"],
                        "question": question,
                    }
                )
            return response(
                {
                    "scope": scope,
                    "topic": topic,
                    "questions": questions,
                    "total": len(rows),
                    "page": data["page"],
                    "has_more": start + PAGE_SIZE < len(rows),
                    "coverage": "reviewed-pairs-only",
                }
            )
        except ValidationError:
            raise
        except Exception as exc:
            raise Unavailable("The verified examination collection is temporarily unavailable.") from exc
