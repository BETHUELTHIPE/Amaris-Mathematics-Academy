"""Export a private aggregate-only observation for scheduled workflow audits."""

import json
import os
import tempfile
from collections import Counter
from datetime import UTC
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from content.student_workflow_admin import TRACKERS, student_steps
from content.tutor_workflow_admin import _recent_streams, _roster, tutor_live_steps
from content.zoom_attendance_views import tutor_presence_enabled
from ops.shared_airflow.workflow_catalog import CATALOG, STATES

SAMPLE_LIMIT = 100


def summarize(role, stream, rows):
    tallies: list[Counter[str]] = [Counter() for _ in CATALOG[role][stream]]
    n = 0
    for timeline in rows:
        n += 1
        for tally, step in zip(tallies, timeline, strict=True):
            tally[step.state] += 1
    return {"sampled": n, "stages": [{state: tally[state] for state in STATES} for tally in tallies]}


def collect(at):
    student = {
        tracker.slug: summarize(
            "student",
            tracker.slug,
            (student_steps(tracker.slug, record) for record in tracker.queryset()[:SAMPLE_LIMIT]),
        )
        for tracker in TRACKERS
    }
    enabled = tutor_presence_enabled()
    live = _roster(at, enabled).order_by("pk")[:SAMPLE_LIMIT]
    tutor = {"live-classes": summarize("tutor", "live-classes", (tutor_live_steps(t, enabled) for t in live))}
    for stream in _recent_streams(at, limit=SAMPLE_LIMIT):
        tutor[stream["slug"]] = summarize("tutor", stream["slug"], (row["steps"] for row in stream["rows"]))
    return {
        "version": 1,
        "observed_at": at.isoformat(),
        "sample_limit": SAMPLE_LIMIT,
        "workflows": {"student": student, "tutor": tutor},
    }


class Command(BaseCommand):
    help = "Write one immutable no-PII workflow snapshot for the current UTC quarter hour."

    def add_arguments(self, parser):
        parser.add_argument("--directory", required=True)

    def handle(self, *args, **options):
        directory = Path(options["directory"]).resolve(strict=True)
        if not directory.is_dir():
            raise CommandError("The private snapshot directory must already exist")
        now = timezone.now().astimezone(UTC)
        slot = now.replace(minute=(now.minute // 15) * 15, second=0, microsecond=0)
        target = directory / ("snapshot-" + slot.strftime("%Y%m%dT%H%MZ") + ".json")
        if target.exists():
            raise CommandError("Snapshot already exists; will not overwrite it")
        data = json.dumps(collect(now), sort_keys=True, separators=(",", ":"))
        fd, temp = tempfile.mkstemp(prefix=".amaris-workflow-", dir=directory)
        try:
            with os.fdopen(fd, "w") as f:
                f.write(data)
                f.flush()
                os.fsync(f.fileno())
            try:
                os.link(temp, target)
            except FileExistsError as exc:
                raise CommandError("Snapshot already exists; will not overwrite it") from exc
        finally:
            Path(temp).unlink(missing_ok=True)
        self.stdout.write(self.style.SUCCESS("Aggregate workflow snapshot created"))
