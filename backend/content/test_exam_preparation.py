import hashlib
import io
import json
import os
from types import SimpleNamespace
from unittest.mock import Mock, patch

from django.urls import reverse
from rest_framework.test import APISimpleTestCase

from .exam_preparation import ExamQuery, scope_of, topic_directory

SCOPE = "caps/grade-12/mathematics/en"
TOPIC = "sequences-and-series"
PAIR = "a" * 64


def fixture():
    identity = {
        "year": 2025,
        "sitting": "may-june",
        "paper": "1",
        "question_number": "2.1(a)",
        "exam_series": "synthetic-fixture",
    }
    row = {
        "pair_id": PAIR,
        "identity": identity,
        "authority": "DBE",
        "marks": 4,
        "approved_for_students": True,
        "self_contained": True,
        "commercial_reuse_cleared": True,
        "rights": "Synthetic test only",
    }
    base = f"curriculum/v1/{SCOPE}/topics/{TOPIC}/exam-preparation/"
    files = {}
    for kind in ("question", "memorandum"):
        key = base + f"2025/may-june/paper-1/synthetic-fixture/{PAIR}/{kind}.json"
        member = {
            "schema_version": 1,
            "scope": SCOPE,
            "topic": TOPIC,
            "pair_id": PAIR,
            "identity": identity,
            "kind": kind,
            "authority": "DBE",
            "marks": 4,
            "rights": row["rights"],
            "commercial_reuse_cleared": True,
            "approved_for_students": True,
            "title": "Synthetic only",
            "locator": "Q2.1(a)",
            "text": "Fixture question" if kind == "question" else "Fixture marking guideline",
        }
        raw = json.dumps(member).encode()
        files[key] = raw
        row[kind] = {"key": key, "sha256": hashlib.sha256(raw).hexdigest()}
    archive = {"schema_version": 1, "scope": SCOPE, "topic": TOPIC, "questions": [row]}
    raw = json.dumps(archive).encode()
    files[base + "archive.json"] = raw
    client = Mock()

    def get_object(**kwargs):
        content = files[kwargs["Key"]]
        return {"Body": io.BytesIO(content), "ContentLength": len(content)}

    client.get_object.side_effect = get_object
    env = {
        "AMARIS_MATH_CURRICULUM_BUCKET": "fixture-private",
        "AMARIS_EXAM_PREPARATION_HASHES": json.dumps({SCOPE + "/" + TOPIC: hashlib.sha256(raw).hexdigest()}),
    }
    return client, files, env


class ExamPreparationTests(APISimpleTestCase):
    def setUp(self):
        self.url = reverse("student-exam-preparations")
        student = SimpleNamespace(pk=1, curriculum="caps", academic_level="Grade 12")
        self.client.force_authenticate(user=SimpleNamespace(pk=1, is_authenticated=True, student=student))
        self.query = {"curriculum": "caps", "level": 12, "subject": "mathematics", "language": "en"}

    def test_scope_validation_and_ordered_candidate_folders(self):
        for level in (2, 3, 4):
            for subject in ("mathematics", "mathematical-literacy"):
                form = ExamQuery(data={"curriculum": "ncv", "level": level, "subject": subject})
                self.assertTrue(form.is_valid())
                self.assertTrue(topic_directory(scope_of(form.validated_data), {}))
        form = ExamQuery(data={"curriculum": "ieb", "level": 2, "subject": "mathematics"})
        self.assertFalse(form.is_valid())
        self.assertEqual(
            sum(len(x) for x in __import__("content.exam_preparation", fromlist=["DIRECTORY"]).DIRECTORY.values()), 107
        )

    @patch("content.exam_preparation.paid_access", return_value=False)
    @patch("content.exam_preparation.s3")
    def test_unpaid_denied_before_storage(self, storage, paid):
        self.assertEqual(self.client.get(self.url, self.query, secure=True).status_code, 403)
        storage.assert_not_called()

    @patch("content.exam_preparation.paid_access", return_value=True)
    @patch("content.exam_preparation.s3")
    def test_other_grades_and_curricula_are_denied_before_storage(self, storage, paid):
        for change in ({"level": 11}, {"curriculum": "ieb"}, {"curriculum": "ncv", "level": 4}):
            response = self.client.get(self.url, {**self.query, **change, "topic": TOPIC}, secure=True)
            self.assertEqual(response.status_code, 403, change)
        storage.assert_not_called()

    @patch("content.exam_preparation.paid_access", return_value=True)
    @patch("content.exam_preparation.s3")
    def test_empty_directory_never_invents_questions(self, storage, paid):
        with patch.dict(os.environ, {"AMARIS_EXAM_PREPARATION_HASHES": "{}"}, clear=False):
            result = self.client.get(self.url, {**self.query, "topic": TOPIC}, secure=True)
            self.assertEqual(result.status_code, 200)
            self.assertEqual(result.data["questions"], [])
            self.assertEqual(result.data["coverage"], "awaiting-reviewed-pairs")
        storage.assert_not_called()

    @patch("content.exam_preparation.paid_access", return_value=True)
    @patch("content.exam_preparation.s3")
    def test_may_june_filter_and_matching_memo(self, storage, paid):
        client, files, env = fixture()
        storage.return_value = client
        with patch.dict(os.environ, env):
            request = {**self.query, "topic": TOPIC, "year": 2025, "sitting": "may-june"}
            result = self.client.get(self.url, request, secure=True)
            self.assertEqual(result.status_code, 200)
            self.assertEqual(result.data["total"], 1)
            self.assertNotIn("memorandum", result.data["questions"][0])
            self.assertEqual(result.data["questions"][0]["identity"]["question_number"], "2.1(a)")
            self.assertEqual(result["Cache-Control"], "private, no-store")
            result = self.client.get(self.url, {**request, "memo": PAIR}, secure=True)
            self.assertEqual(result.data["memorandum"]["text"], "Fixture marking guideline")
            self.assertEqual(
                self.client.get(self.url, {**request, "sitting": "november"}, secure=True).data["total"], 0
            )
            memo_key = next(key for key in files if key.endswith("/memorandum.json"))
            files[memo_key] = b"tampered"
            self.assertEqual(self.client.get(self.url, request, secure=True).status_code, 503)
