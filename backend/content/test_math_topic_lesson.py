import hashlib
import io
import json
import os
import unittest
from unittest.mock import Mock, patch

from .math_required_curriculum import CurriculumUnavailable
from .test_math_required_curriculum import evidence_objects, s3_fixture
from .math_topic_lesson import (LESSON_SECONDS, SCENE_SECONDS, SCHEDULE, YEARS,
                                AUDIO_RATE, FRAME_SAMPLES, TopicLessonRejected, archive_context, step_slots, validate_story)

SCOPE = "caps/grade-10/mathematics/en"
TOPIC = "number-patterns"


def curriculum():
    return {"scope": SCOPE, "topic": {"id": TOPIC, "title": "Number Patterns"},
            "release_sha256": "a" * 64, "references": [{"id": "policy-one", "kind": "policy"},
                                                      {"id": "book-one", "kind": "textbook"}]}


def archive():
    def ref(year, kind):
        return {"id": f"{kind}-{year}", "year": year, "kind": kind, "pair_id": f"pair-{year}",
                "title": "Synthetic source", "locator": "page 1", "rights": "Synthetic fixture",
                "excerpt": "Synthetic evidence.", "approved_for_ai": True, "sha256": "b" * 64,
                "object_key": f"curriculum/v1/{SCOPE}/topics/{TOPIC}/{kind}/{year}/fixture.json"}
    return {"schema_version": 1, "scope": SCOPE, "topic": TOPIC, "years": [
        {"year": year, **{kind: ref(year, kind) for kind in ("exam-paper", "memorandum")}} for year in YEARS]}


def load_archive(data):
    objects = evidence_objects([row[kind] for row in data["years"] for kind in ("exam-paper", "memorandum")])
    raw = json.dumps(data).encode()
    client = Mock()
    s3_fixture(client, f"curriculum/v1/{SCOPE}/topics/{TOPIC}/exam-archive.json", raw, objects)
    with patch.dict(os.environ, {"AMARIS_MATH_CURRICULUM_BUCKET": "fixture",
                                 "AMARIS_MATH_TOPIC_ARCHIVE_HASHES":
                                     json.dumps({f"{SCOPE}/{TOPIC}": hashlib.sha256(raw).hexdigest()})}):
        return archive_context(client, curriculum())


def story():
    return [{"kind": kind, "year": year, "title": "Synthetic teaching board", "steps": [{"board": "d = 7 − 3 = 4", "explanation": " ".join(["Synthetic teaching words"] * 7)},
                       {"board": "Tₙ = 4n − 1", "explanation": " ".join(["Synthetic explanation words"] * 7)}],
             "source_ids": [f"exam-paper-{year}", f"memorandum-{year}"] if year else ["book-one"]}
            for kind, year in SCHEDULE]


class TopicLessonTests(unittest.TestCase):
    def test_exact_coverage_and_nine_hundred_seconds(self):
        approved = load_archive(archive())
        result = validate_story(story(), curriculum(), approved)
        self.assertEqual(YEARS, tuple(range(2025, 2014, -1)))
        self.assertEqual(len(result), 30)
        self.assertEqual(sum(s["seconds"] for s in result), LESSON_SECONDS)
        self.assertEqual(result[-1]["start"] + SCENE_SECONDS, 900)
        self.assertEqual([s["year"] for s in result if s["kind"] == "exam-question"], list(YEARS))

    def test_missing_year_and_mismatched_memorandum(self):
        data = archive()
        data["years"].pop()
        with self.assertRaises(CurriculumUnavailable):
            load_archive(data)
        data = archive()
        data["years"][0]["memorandum"]["pair_id"] = "wrong-pair"
        with self.assertRaises(CurriculumUnavailable):
            load_archive(data)

    def test_wrong_topic_and_unapproved_sources(self):
        data = archive()
        data["topic"] = "another-topic"
        with self.assertRaises(CurriculumUnavailable):
            load_archive(data)
        data = archive()
        data["years"][0]["exam-paper"]["approved_for_ai"] = False
        with self.assertRaises(CurriculumUnavailable):
            load_archive(data)

    def test_wrong_year_citation_or_overcrowding_rejected(self):
        approved = load_archive(archive())
        for mutate in (lambda s: s[4].update(source_ids=["exam-paper-2015", "memorandum-2015"]),
                       lambda s: s[0].update(steps=s[0]["steps"] * 3),
                       lambda s: s[0]["steps"][0].update(explanation="Too short"),
                       lambda s: s[0]["steps"][0].update(board="First\nSecond"),
                       lambda s: s.pop()):
            with self.subTest(mutate=mutate), self.assertRaises(TopicLessonRejected):
                scenes = story()
                mutate(scenes)
                validate_story(scenes, curriculum(), approved)


    def test_separate_step_explanations_and_board_content(self):
        scenes = validate_story(story(), curriculum(), load_archive(archive()))
        first, second = scenes[0]["steps"]
        self.assertEqual(first["board"], "d = 7 − 3 = 4")
        self.assertEqual(second["board"], "Tₙ = 4n − 1")
        self.assertNotEqual(first["explanation"], second["explanation"])

    def test_step_slots_follow_audio_and_total_exactly_thirty_seconds(self):
        counts = [7 * AUDIO_RATE + 17, 11 * AUDIO_RATE + 31]
        slots = step_slots(counts)
        self.assertEqual(sum(slots), SCENE_SECONDS * AUDIO_RATE)
        for count, slot in zip(counts, slots, strict=True):
            self.assertEqual(slot % FRAME_SAMPLES, 0)
            self.assertGreaterEqual(slot - count, 15 * FRAME_SAMPLES)
        self.assertGreater(slots[1], slots[0])

    def test_no_rushing_or_empty_narration_to_force_duration(self):
        for counts in ([AUDIO_RATE], [10 * AUDIO_RATE], [15 * AUDIO_RATE, 15 * AUDIO_RATE], []):
            with self.subTest(counts=counts), self.assertRaises(TopicLessonRejected):
                step_slots(counts)
