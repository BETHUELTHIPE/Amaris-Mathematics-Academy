import hashlib
import io
import json
import os
import unittest
from unittest.mock import Mock, patch

from .math_required_curriculum import CurriculumUnavailable, required_context


SCOPE = "caps/grade-10/mathematics/en"
PREFIX = "curriculum/v1/" + SCOPE + "/"


def fixture():
    def ref(kind, ident, pair=None):
        item = {"id": ident, "kind": kind, "title": "Synthetic " + kind,
                "locator": "page 1", "rights": "Synthetic fixture", "approved_for_ai": True,
                "sha256": "a" * 64, "excerpt": "Synthetic source text.",
                "object_key": PREFIX + ("policy/" if kind == "policy" else
                                         "topics/algebra/" + kind + "/") + ident + ".pdf"}
        if pair:
            item["pair_id"] = pair
        return item
    return {"schema_version": 1, "scope": SCOPE, "academic_year": 2026,
            "topics": [{"id": "algebra", "title": "Algebra", "aliases": ["Algebraic expressions"],
                        "sequence": 1, "term": 1, "week": 1,
                        "references": [ref("policy", "policy-one"), ref("textbook", "book-one"),
                                       ref("exam-paper", "exam-one", "pair-one"),
                                       ref("memorandum", "memo-one", "pair-one")]}]}


class RequiredCurriculumTests(unittest.TestCase):
    def retrieve(self, data, *, digest=None, topic="Algebra", grade=10):
        raw = json.dumps(data).encode()
        client = Mock()
        client.get_object.return_value = {"Body": io.BytesIO(raw), "ContentLength": len(raw)}
        env = {"AMARIS_MATH_CURRICULUM_BUCKET": "private-fixture",
               "AMARIS_MATH_CURRICULUM_MANIFEST_HASHES":
                   json.dumps({SCOPE: digest or hashlib.sha256(raw).hexdigest()})}
        with patch.dict(os.environ, env):
            result = required_context(client, grade=grade, subject="mathematics", language="en", topic=topic)
        client.get_object.assert_called_once_with(Bucket="private-fixture", Key=PREFIX + "manifest.json")
        return result

    def test_exact_topic_and_source_types(self):
        result = self.retrieve(fixture(), topic="algebraic expressions")
        self.assertEqual(result["topic"]["sequence"], 1)
        self.assertEqual({r["kind"] for r in result["references"]},
                         {"policy", "textbook", "exam-paper", "memorandum"})
        self.assertNotIn("object_key", result["references"][0])

    def test_wrong_grade_or_topic_and_tampered_manifest_fail_closed(self):
        for kwargs in ({"grade": 11}, {"topic": "calculus"}, {"digest": "b" * 64}):
            with self.subTest(kwargs=kwargs), self.assertRaises(CurriculumUnavailable):
                self.retrieve(fixture(), **kwargs)

    def test_missing_textbook_unpaired_exam_unapproved_and_wrong_path(self):
        for mutate in (
            lambda refs: refs.pop(1),
            lambda refs: refs.pop(),
            lambda refs: refs[1].update(approved_for_ai=False),
            lambda refs: refs[1].update(object_key="private/student/example.pdf"),
        ):
            with self.subTest(mutate=mutate), self.assertRaises(CurriculumUnavailable):
                data = fixture()
                mutate(data["topics"][0]["references"])
                self.retrieve(data)

    def test_out_of_order_topic_rejected(self):
        data = fixture()
        data["topics"][0]["sequence"] = 2
        with self.assertRaises(CurriculumUnavailable):
            self.retrieve(data)

    def test_missing_config_or_s3_failure(self):
        client = Mock()
        with patch.dict(os.environ, {}, clear=True), self.assertRaises(CurriculumUnavailable):
            required_context(client, grade=10, subject="mathematics", language="en", topic="algebra")
        client.get_object.assert_not_called()


    def test_ieb_never_falls_back_to_caps_and_requires_ieb_guidelines(self):
        data = fixture()
        scope = SCOPE.replace("caps/", "ieb/", 1)
        data["scope"] = scope
        refs = data["topics"][0]["references"]
        for ref in refs:
            ref["object_key"] = ref["object_key"].replace("curriculum/v1/caps/", "curriculum/v1/ieb/", 1)
            if ref["kind"] in ("exam-paper", "memorandum"):
                ref["authority"] = "IEB"
        def retrieve_ieb():
            raw = json.dumps(data).encode()
            client = Mock()
            client.get_object.return_value = {"Body": io.BytesIO(raw), "ContentLength": len(raw)}
            env = {"AMARIS_MATH_CURRICULUM_BUCKET": "private-fixture",
                   "AMARIS_MATH_CURRICULUM_MANIFEST_HASHES": json.dumps({scope: hashlib.sha256(raw).hexdigest()})}
            with patch.dict(os.environ, env):
                result = required_context(client, curriculum="ieb", grade=10, subject="mathematics",
                                          language="en", topic="Algebra")
            client.get_object.assert_called_once_with(Bucket="private-fixture", Key="curriculum/v1/" + scope + "/manifest.json")
            return result
        with self.assertRaises(CurriculumUnavailable):
            retrieve_ieb()
        refs.append({**refs[0], "id": "ieb-sag", "kind": "assessment-guideline", "authority": "IEB"})
        self.assertEqual(retrieve_ieb()["scope"], scope)
        refs[-1]["authority"] = "DBE"
        with self.assertRaises(CurriculumUnavailable):
            retrieve_ieb()

    def test_ieb_requires_its_own_release_hash(self):
        client = Mock()
        with patch.dict(os.environ, {"AMARIS_MATH_CURRICULUM_BUCKET": "private-fixture",
                                    "AMARIS_MATH_CURRICULUM_MANIFEST_HASHES": json.dumps({SCOPE: "a" * 64})}, clear=True):
            with self.assertRaises(CurriculumUnavailable):
                required_context(client, curriculum="ieb", grade=10, subject="mathematics", language="en", topic="algebra")
        client.get_object.assert_not_called()
