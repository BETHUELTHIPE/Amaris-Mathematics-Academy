import hashlib
import json
import os
import unittest
import uuid
from types import SimpleNamespace
from unittest.mock import Mock, patch

from .math_exam_activity import issue, options, verify_issued
from .math_required_curriculum import CurriculumUnavailable
from .test_math_required_curriculum import evidence_objects, s3_fixture

SCOPE = "ieb/grade-12/mathematics/en/number-patterns"


def fixture(scope=SCOPE, paper_number=1, authority="IEB"):
    course, topic = scope.rsplit("/", 1)
    prefix = f"curriculum/v1/{course}/topics/{topic}/"
    pairs = []
    for n in range(1, 11):
        year = 2015 + n
        row = {"year": year, "sitting": "main", "paper_number": paper_number, "question_number": "2.1"}
        for field, kind in (("question", "exam-paper"), ("memorandum", "memorandum")):
            row[field] = {
                "id": f"{kind}-{n}",
                "pair_id": f"pair-{n}",
                "kind": kind,
                "authority": authority,
                "year": year,
                "title": "Synthetic test fixture only",
                "locator": "Question 2.1",
                "rights": "Synthetic fixture",
                "approved_for_ai": True,
                "object_key": prefix + f"{kind}/{year}/fixture.json",
                "excerpt": (
                    f"Fixture question {n}"
                    if field == "question"
                    else json.dumps({**row_identity(row), "marks": 1, "answer": n, "steps": [f"Fixture step {n}"]})
                ),
            }
        pairs.append(row)
    return {"schema_version": 1, "scope": scope, "pairs": pairs}


def row_identity(row):
    return {key: row[key] for key in ("year", "sitting", "paper_number", "question_number")}


class ExamActivityTests(unittest.TestCase):
    def connect(self, data, corrupt=False):
        scope = data["scope"]
        course, topic = scope.rsplit("/", 1)
        prefix = f"curriculum/v1/{course}/topics/{topic}/"
        refs = [row[k] for row in data["pairs"] for k in ("question", "memorandum")]
        objects = evidence_objects(refs)
        if corrupt:
            objects[next(iter(objects))] = b"tampered"
        raw = json.dumps(data).encode()
        client = Mock()
        s3_fixture(client, prefix + "activity-archive.json", raw, objects)
        env = {
            "AMARIS_MATH_CURRICULUM_BUCKET": "private-fixture",
            "AMARIS_MATH_ACTIVITY_ARCHIVE_HASHES": json.dumps({scope: hashlib.sha256(raw).hexdigest()}),
        }
        return client, env

    def test_exact_memo_and_fresh_questions(self):
        client, env = self.connect(fixture())
        with patch.dict(os.environ, env, clear=True):
            self.assertEqual(options(), {"ieb-mathematics": {"12": ["number-patterns"]}})
            first = issue(client, "ieb-mathematics", "12", "number-patterns", uuid.uuid4())
            second = issue(
                client,
                "ieb-mathematics",
                "12",
                "number-patterns",
                uuid.uuid4(),
                excluded=[row["provenance"]["pair_id"] for row in first],
            )
            self.assertFalse({r["provenance"]["pair_id"] for r in first} & {r["provenance"]["pair_id"] for r in second})
            activity = SimpleNamespace(
                track="ieb-mathematics", level="12", topic="number-patterns", rubric=first, possible_marks=5
            )
            self.assertTrue(verify_issued(client, activity))
            first[0]["answer"] += 1
            with self.assertRaises(CurriculumUnavailable):
                verify_issued(client, activity)

    def test_ncv_levels_two_to_four_for_both_subjects(self):
        for level in ("2", "3", "4"):
            for subject in ("mathematics", "mathematical-literacy"):
                track = "ncv-" + subject
                topic = "numbers"
                scope = f"ncv/level-{level}/{subject}/en/{topic}"
                paper_number = ("X" if subject == "mathematical-literacy" else "Y") if level in ("3", "4") else 1
                client, env = self.connect(fixture(scope, paper_number=paper_number, authority="DHET"))
                with self.subTest(level=level, subject=subject), patch.dict(os.environ, env, clear=True):
                    self.assertEqual(options(), {track: {level: [topic]}})
                    items = issue(client, track, level, topic, uuid.uuid4())
                    self.assertEqual(len(items), 5)
                    self.assertTrue(all(item["provenance"]["scope"] == scope for item in items))
                    activity = SimpleNamespace(track=track, level=level, topic=topic, rubric=items, possible_marks=5)
                    self.assertTrue(verify_issued(client, activity))

    def test_wrong_scope_unapproved_memo_and_tampered_bytes_fail_closed(self):
        for problem in ("scope", "pair", "authority", "tampered"):
            data = fixture()
            if problem == "scope":
                data["scope"] = "caps/grade-12/mathematics/en/number-patterns"
            if problem == "pair":
                data["pairs"][0]["memorandum"]["pair_id"] = "different"
            if problem == "authority":
                data["pairs"][0]["memorandum"]["authority"] = "DBE"
            client, env = self.connect(data, corrupt=problem == "tampered")
            with self.subTest(problem=problem), patch.dict(os.environ, env, clear=True):
                with self.assertRaises(CurriculumUnavailable):
                    issue(client, "ieb-mathematics", "12", "number-patterns", uuid.uuid4())

    def test_missing_release_no_fallback(self):
        with patch.dict(os.environ, {}, clear=True):
            self.assertEqual(options(), {})
            with self.assertRaises(CurriculumUnavailable):
                issue(Mock(), "caps-mathematics", "10", "algebra", uuid.uuid4())
