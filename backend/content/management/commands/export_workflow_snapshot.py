"""Export a private aggregate-only observation for scheduled workflow audits."""

import json
import os
import signal
import tempfile
import threading
from collections import Counter
from datetime import UTC
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError
from django.db import DatabaseError, connection, connections, transaction
from django.utils import timezone

from content.student_workflow_admin import TRACKERS, student_steps
from content.tutor_workflow_admin import _recent_streams, _roster, tutor_live_steps
from content.zoom_attendance_views import tutor_presence_enabled
from ops.shared_airflow.workflow_catalog import CATALOG, STATES

SAMPLE_LIMIT = 100
KEEP = 8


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


def write_snapshot(directory, now=None):
    """Write the snapshot of the current quarter hour. None when it was already written."""
    now = (now or timezone.now()).astimezone(UTC)
    slot = now.replace(minute=(now.minute // 15) * 15, second=0, microsecond=0)
    target = directory / ("snapshot-" + slot.strftime("%Y%m%dT%H%MZ") + ".json")
    if target.exists():
        return None
    own_transaction = not connection.in_atomic_block
    with transaction.atomic():
        if own_transaction and connection.vendor == "postgresql":
            with connection.cursor() as cursor:  # One moment in time, and nothing here may change data.
                cursor.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
        data = json.dumps(collect(now), sort_keys=True, separators=(",", ":"))
    fd, temp = tempfile.mkstemp(prefix=".amaris-workflow-", dir=directory)
    try:
        with os.fdopen(fd, "w") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.chmod(temp, 0o644)  # Airflow reads it as another user. It holds counts only.
        try:
            os.link(temp, target)
        except FileExistsError:
            return None
    finally:
        Path(temp).unlink(missing_ok=True)
    return target


def watch(directory, stopping):
    """Write each quarter hour's snapshot at its start, until told to stop."""
    while not stopping.is_set():
        now = timezone.now().astimezone(UTC)
        # Airflow reads the snapshot three minutes into the quarter hour and refuses one made later.
        if now.minute % 15 < 3:
            try:
                if write_snapshot(directory, now):
                    print("Workflow snapshot written", flush=True)
                for old in sorted(directory.glob("snapshot-*.json"))[:-KEEP]:
                    old.unlink(missing_ok=True)
            except (DatabaseError, OSError) as error:
                print("Workflow snapshot failed:", type(error).__name__, flush=True)
            finally:
                connections.close_all()
        (directory / "alive").touch()
        stopping.wait(20)


class Command(BaseCommand):
    help = "Write one immutable no-PII workflow snapshot for the current UTC quarter hour."

    def add_arguments(self, parser):
        parser.add_argument("--directory", required=True)
        parser.add_argument("--watch", action="store_true", help="Keep running, and write one every quarter hour")

    def handle(self, *args, **options):
        directory = Path(options["directory"]).resolve(strict=True)
        if not directory.is_dir():
            raise CommandError("The private snapshot directory must already exist")
        if options["watch"]:
            stopping = threading.Event()
            for name in (signal.SIGTERM, signal.SIGINT):
                signal.signal(name, lambda *_: stopping.set())
            return watch(directory, stopping)
        if write_snapshot(directory) is None:
            raise CommandError("Snapshot already exists; will not overwrite it")
        self.stdout.write(self.style.SUCCESS("Aggregate workflow snapshot created"))
