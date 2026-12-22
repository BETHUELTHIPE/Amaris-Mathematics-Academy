"""Private AI Tutor reporting. No network, storage, or email side effects here."""

from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any
from uuid import UUID
from zoneinfo import ZoneInfo

SAST = ZoneInfo("Africa/Johannesburg")
PASS_PERCENT = 80


@dataclass(frozen=True)
class Score:
    attempt_id: UUID
    track: str
    level: str
    subject: str
    topic: str
    marked_at: datetime
    awarded: int
    possible: int

    def __post_init__(self):
        if self.marked_at.tzinfo is None or self.marked_at.utcoffset() is None:
            raise ValueError("Marked timestamp requires a timezone.")
        if type(self.awarded) is not int or type(self.possible) is not int or not 0 <= self.awarded <= self.possible:
            raise ValueError("Invalid integer marks.")
        if self.possible == 0:
            raise ValueError("Unmarked activities must not be reported.")

    @property
    def scope(self):
        return self.track, self.level, self.subject, self.topic

    @property
    def passed(self):
        return self.awarded * 100 >= PASS_PERCENT * self.possible


def validate_window(start, end, *, days):
    """Reject accidental manual backfills and windows with guessed boundaries."""
    if any(point.tzinfo is None or point.utcoffset() is None for point in (start, end)):
        raise ValueError("Reporting timestamps require timezones.")
    start, end = start.astimezone(SAST), end.astimezone(SAST)
    if start.time() != end.time() or end - start != timedelta(days=days):
        raise ValueError("Reporting window has the wrong length.")
    return start, end


def build_snapshot(
    *,
    learner_id: UUID,
    scores: Iterable[Score],
    start: datetime,
    end: datetime,
    kind: str,
    guardian_authorization_id: UUID | None = None,
    threshold: int = 3,
):
    """Build one immutable, replay-safe work item per learner and reporting window.

    Scores come from the same owner only. Include all final scores in [start,end)
    and at least the last `threshold` final attempts per scope before start.
    Pending, uncertain, timed out, void and ungraded attempts are never scores.
    """
    if kind not in ("progress", "support") or type(threshold) is not int or not 2 <= threshold <= 10:
        raise ValueError("Invalid reporting policy.")
    start, end = validate_window(start, end, days=14 if kind == "progress" else 1)
    timeline = sorted(scores, key=lambda s: (s.marked_at, s.attempt_id))
    if len(timeline) != len({entry.attempt_id for entry in timeline}):
        raise ValueError("Duplicate attempt.")
    inside = [entry for entry in timeline if start <= entry.marked_at < end]
    if not inside:
        return None
    snapshot = {
        "schema": 1,
        "learner_id": str(learner_id),
        "kind": kind,
        "start": start.isoformat(),
        "end": end.isoformat(),
        "guardian_authorization_id": str(guardian_authorization_id) if guardian_authorization_id else None,
    }
    if kind == "progress":
        snapshot["marks"] = [
            {
                "attempt_id": str(entry.attempt_id),
                "track": entry.track,
                "level": entry.level,
                "subject": entry.subject,
                "topic": entry.topic,
                "marked_at": entry.marked_at.astimezone(SAST).isoformat(),
                "awarded": entry.awarded,
                "possible": entry.possible,
                "passed": entry.passed,
            }
            for entry in inside
        ]
        return snapshot
    streaks = defaultdict(int)
    open_thresholds: dict[Any, Any] = {}
    for entry in timeline:
        if entry.marked_at >= end:
            break
        if entry.passed:
            streaks[entry.scope] = 0
            open_thresholds.pop(entry.scope, None)
            continue
        streaks[entry.scope] += 1
        if streaks[entry.scope] == threshold and entry.marked_at >= start:
            open_thresholds[entry.scope] = entry
    if not open_thresholds:
        return None
    snapshot["support"] = [
        {
            "attempt_id": str(entry.attempt_id),
            "track": entry.track,
            "level": entry.level,
            "subject": entry.subject,
            "topic": entry.topic,
            "threshold": threshold,
        }
        for _, entry in sorted(open_thresholds.items())
    ]
    return snapshot
