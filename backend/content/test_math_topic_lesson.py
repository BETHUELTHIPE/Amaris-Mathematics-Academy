import hashlib
import json
import os
import unittest
from unittest.mock import Mock, patch

from .math_required_curriculum import CurriculumUnavailable
from .math_topic_lesson import (
    AUDIO_RATE,
    FRAME_SAMPLES,
    LESSON_SECONDS,
    SCHEDULE,
    TEACH_SCHEDULE,
    YEARS,
    TopicLessonRejected,
    archive_context,
    step_slots,
    validate_story,
)
from .test_math_required_curriculum import evidence_objects, s3_fixture

SCOPE = "caps/grade-10/mathematics/en"
TOPIC = "number-patterns"


def curriculum():
    return {
        "scope": SCOPE,
        "topic": {"id": TOPIC, "title": "Number Patterns"},
        "release_sha256": "a" * 64,
        "references": [{"id": "policy-one", "kind": "policy"}, {"id": "book-one", "kind": "textbook"}],
    }


def archive():
    def ref(year, kind):
        return {
            "id": f"{kind}-{year}",
            "year": year,
            "kind": kind,
            "pair_id": f"pair-{year}",
            "title": "Synthetic source",
            "locator": "page 1",
            "rights": "Synthetic fixture",
            "excerpt": "Synthetic evidence.",
            "approved_for_ai": True,
            "sha256": "b" * 64,
            "object_key": f"curriculum/v1/{SCOPE}/topics/{TOPIC}/{kind}/{year}/fixture.json",
        }

    return {
        "schema_version": 1,
        "scope": SCOPE,
        "topic": TOPIC,
        "years": [{"year": year, **{kind: ref(year, kind) for kind in ("exam-paper", "memorandum")}} for year in YEARS],
    }


def load_archive(data):
    objects = evidence_objects([row[kind] for row in data["years"] for kind in ("exam-paper", "memorandum")])
    raw = json.dumps(data).encode()
    client = Mock()
    s3_fixture(client, f"curriculum/v1/{SCOPE}/topics/{TOPIC}/exam-archive.json", raw, objects)
    with patch.dict(
        os.environ,
        {
            "AMARIS_MATH_CURRICULUM_BUCKET": "fixture",
            "AMARIS_MATH_TOPIC_ARCHIVE_HASHES": json.dumps({f"{SCOPE}/{TOPIC}": hashlib.sha256(raw).hexdigest()}),
        },
    ):
        return archive_context(client, curriculum())


def story(schedule=SCHEDULE):
    return [
        {
            "kind": kind,
            "year": year,
            "title": "Synthetic teaching board",
            "steps": [
                {"board": "d = 7 − 3 = 4", "explanation": " ".join(["Synthetic teaching words"] * 7)},
                {"board": "Tₙ = 4n − 1", "explanation": " ".join(["Synthetic explanation words"] * 7)},
            ],
            "source_ids": [f"exam-paper-{year}", f"memorandum-{year}"] if year else ["book-one"],
        }
        for kind, year in schedule
    ]


class TopicLessonTests(unittest.TestCase):
    def test_exam_review_keeps_all_verified_years_without_fixed_timeline(self):
        approved = load_archive(archive())
        result = validate_story(story(), curriculum(), approved)
        self.assertEqual(YEARS, tuple(range(2025, 2014, -1)))
        self.assertEqual(len(result), 30)
        self.assertEqual(result[-1]["scene_count"], 30)
        self.assertEqual(LESSON_SECONDS, 15 * 60)
        self.assertNotIn("seconds", result[-1])
        self.assertEqual([s["year"] for s in result if s["kind"] == "exam-question"], list(YEARS))

    def test_teaching_uses_same_topic_and_approved_textbook_without_exam_archive(self):
        pages = story(TEACH_SCHEDULE)
        validated = validate_story(pages, curriculum(), None)
        self.assertEqual(len(validated), 12)
        self.assertEqual(validated[0]["kind"], "objective")
        self.assertEqual([page["kind"] for page in validated[-3:]], ["practice-question", "practice-solution", "recap"])
        self.assertTrue(all(page["year"] is None for page in validated))
        pages[4]["source_ids"] = ["policy-one"]
        with self.assertRaises(TopicLessonRejected):
            validate_story(pages, curriculum(), None)
        pages[4]["source_ids"] = ["exam-paper-2025", "memorandum-2025"]
        with self.assertRaises(TopicLessonRejected):
            validate_story(pages, curriculum(), None)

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
        for mutate in (
            lambda s: s[4].update(source_ids=["exam-paper-2015", "memorandum-2015"]),
            lambda s: s[0].update(steps=s[0]["steps"] * 3),
            lambda s: s[0]["steps"][0].update(explanation="Too short"),
            lambda s: s[0]["steps"][0].update(board="First\nSecond"),
            lambda s: s.pop(),
        ):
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

    def test_step_slots_follow_audio_without_padding_to_thirty_seconds(self):
        counts = [7 * AUDIO_RATE + 17, 11 * AUDIO_RATE + 31]
        slots = step_slots(counts)
        self.assertLess(sum(slots), 20 * AUDIO_RATE)
        self.assertEqual(sum(step_slots(counts, practice_pause=True)) - sum(slots), 4 * AUDIO_RATE)
        for count, slot in zip(counts, slots, strict=True):
            self.assertEqual(slot % FRAME_SAMPLES, 0)
            self.assertGreaterEqual(slot - count, 15 * FRAME_SAMPLES)
        self.assertGreater(slots[1], slots[0])

    def test_no_rushing_or_empty_narration_to_force_duration(self):
        for counts in ([AUDIO_RATE], [10 * AUDIO_RATE], [15 * AUDIO_RATE, 15 * AUDIO_RATE], []):
            with self.subTest(counts=counts), self.assertRaises(TopicLessonRejected):
                step_slots(counts)
