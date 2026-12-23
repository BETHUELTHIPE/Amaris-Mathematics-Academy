"""Synthetic tests for private Amaris AI Tutor report planning and S3 archive logic."""

from datetime import datetime, timedelta, timezone
from uuid import UUID
from unittest import TestCase, main

from content.math_tutor_reporting import SAST, Score, build_snapshot
from content.math_tutor_report_archive import PREFIX, store_once


START = datetime(2026, 12, 14, 8, tzinfo=SAST)
LEARNER = UUID(int=101)
GUARDIAN = UUID(int=102)


def score(n, *, minutes=1, awarded=3, possible=5, topic="Algebra", level="10", track="caps-mathematics"):
    return Score(
        UUID(int=n), track, level, track, topic, START + timedelta(minutes=minutes), awarded, possible,
    )


def report(rows, *, kind="support", guardian=GUARDIAN, threshold=3):
    return build_snapshot(
        learner_id=LEARNER, scores=rows, start=START, guardian_authorization_id=guardian,
        end=START + timedelta(days=14 if kind == "progress" else 1), kind=kind, threshold=threshold,
    )


class FakeS3Error(Exception):
    def __init__(self, code):
        self.response = {"ResponseMetadata": {"HTTPStatusCode": code}}


class FakeS3:
    def __init__(self):
        self.objects = {}
        self.fail = None

    def put_object(self, **kwargs):
        if self.fail:
            raise FakeS3Error(self.fail)
        key = kwargs["Key"]
        if key in self.objects:
            raise FakeS3Error(412)
        self.objects[key] = kwargs


class TestReports(TestCase):
    def test_progress_end_exclusive_and_exact_pass_mark(self):
        rows = [
            score(1, minutes=-1),
            score(2, minutes=0, awarded=4),
            score(3, minutes=60, awarded=799, possible=1000),
            score(4, minutes=14 * 1440),
        ]
        snapshot = report(reversed(rows), kind="progress", guardian=None)
        self.assertEqual([m["passed"] for m in snapshot["marks"]], [True, False])
        self.assertEqual(len(snapshot["marks"]), 2)
        self.assertEqual(snapshot["start"], "2026-12-14T08:00:00+02:00")
        self.assertIsNone(snapshot["guardian_authorization_id"])

    def test_support_crosses_window_and_ignores_other_subject(self):
        rows = [
            score(1, minutes=-30), score(2, minutes=-20),
            score(3, minutes=-10, track="caps-mathematical-literacy"),
            score(4, minutes=4), score(5, minutes=5),
        ]
        snapshot = report(rows)
        self.assertEqual(snapshot["support"], [{
            "attempt_id": str(UUID(int=4)), "track": "caps-mathematics", "level": "10",
            "subject": "caps-mathematics", "topic": "Algebra", "threshold": 3,
        }])
        self.assertEqual(snapshot["guardian_authorization_id"], str(GUARDIAN))
        self.assertNotIn("marks", snapshot)

    def test_prior_streak_does_not_renotify(self):
        self.assertIsNone(report([score(i, minutes=i - 4) for i in range(1, 6)]))

    def test_recovery_suppresses_stale_notice(self):
        self.assertIsNone(report([score(1), score(2), score(3), score(4, awarded=4)]))

    def test_recovery_allows_new_streak(self):
        rows = [score(i, minutes=i, awarded=4 if i == 4 else 3) for i in range(1, 8)]
        self.assertEqual(report(rows)["support"][0]["attempt_id"], str(UUID(int=7)))

    def test_topics_and_grades_do_not_mix(self):
        self.assertIsNone(report([score(1), score(2, topic="Angles"), score(3, level="11")]))

    def test_threshold_configurable(self):
        self.assertEqual(report([score(1), score(2)], threshold=2)["support"][0]["threshold"], 2)

    def test_invalid_or_duplicate_evidence_rejected(self):
        for awarded, possible in ((6, 5), (0, 0), (-1, 5), (4.2, 5), (True, 5)):
            with self.subTest(awarded=awarded, possible=possible), self.assertRaises(ValueError):
                score(1, awarded=awarded, possible=possible)
        with self.assertRaises(ValueError):
            report([score(1), score(1)])
        with self.assertRaises(ValueError):
            Score(UUID(int=1), "caps", "10", "math", "topic", START.replace(tzinfo=None), 1, 5)

    def test_same_window_archive_is_write_once_and_encrypted(self):
        storage = FakeS3()
        snapshot = report([score(1)], kind="progress")
        self.assertTrue(store_once(storage, "private-test-archive", snapshot))
        self.assertFalse(store_once(storage, "private-test-archive", snapshot))
        key, options = next(iter(storage.objects.items()))
        self.assertTrue(key.startswith(PREFIX + "progress/2026-12-14/"))
        self.assertNotIn(str(LEARNER), key)
        self.assertNotIn(str(GUARDIAN), key)
        self.assertEqual(options["IfNoneMatch"], "*")
        self.assertEqual(options["ServerSideEncryption"], "AES256")
        self.assertEqual(options["CacheControl"], "private, no-store")
        self.assertNotIn("ACL", options)

    def test_409_or_access_denied_is_not_mistaken_for_success(self):
        storage = FakeS3()
        snapshot = report([score(1)], kind="progress")
        for status in (403, 409, 503):
            storage.fail = status
            with self.assertRaises(FakeS3Error):
                store_once(storage, "private-test-archive", snapshot)


if __name__ == "__main__":
    main()
