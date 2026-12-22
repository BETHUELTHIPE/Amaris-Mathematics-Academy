"""Read-only Celery task inventory and opt-in, metadata-only worker inspection."""

import re
from collections import Counter
from collections.abc import Mapping
from datetime import timedelta
from functools import lru_cache
from typing import Any

from celery.schedules import crontab, schedule
from django.core.cache.backends.locmem import LocMemCache
from django.utils import timezone

from .celery import app

TASK_NAME = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,254}\Z")
SNAPSHOT_KEY = "admin:automated-tasks:worker-snapshot:v1"
SNAPSHOT_TTL = 12
REPLY_TIMEOUT = 1.25
_snapshot_cache = LocMemCache("amaris-celery-inspection", {"TIMEOUT": SNAPSHOT_TTL, "OPTIONS": {"MAX_ENTRIES": 2}})


def _name(value):
    return value if isinstance(value, str) and TASK_NAME.fullmatch(value) else None


@lru_cache(maxsize=1)
def _registered_here():
    app.loader.import_default_modules()
    return tuple(sorted(name for name in app.tasks if _name(name)))


def _queue(task, options=None):
    routes = app.conf.task_routes
    configured = routes.get(task) if isinstance(routes, Mapping) else None
    configured = configured.get("queue") if isinstance(configured, Mapping) else configured
    configured = options.get("queue") if isinstance(options, Mapping) and options.get("queue") else configured
    return _name(configured) or _name(app.conf.task_default_queue) or "Default"


def _schedule_label(value):
    if isinstance(value, (int, float)):
        return f"Every {value:g} seconds"
    # Celery's normalized schedule types contain timing data, never task arguments.
    if isinstance(value, crontab):
        return "Cron " + " ".join(
            str(getattr(value, f"_orig_{name}"))
            for name in (
                "minute",
                "hour",
                "day_of_month",
                "month_of_year",
                "day_of_week",
            )
        )
    if isinstance(value, schedule) and value.run_every is not None:
        return f"Every {value.run_every.total_seconds():g} seconds"
    if isinstance(value, timedelta):
        return f"Every {value.total_seconds():g} seconds"
    return "Custom schedule"


def _snapshot():
    replies = {}
    connection_options: dict[str, Any] = {"connect_timeout": 1}
    broker = app.conf.broker_read_url or app.conf.broker_url or ""
    if isinstance(broker, str) and broker.split(":", 1)[0] in {"redis", "rediss", "sentinel"}:
        connection_options["transport_options"] = dict(
            app.conf.broker_transport_options or {},
            socket_connect_timeout=1,
            socket_timeout=2,
            retry_on_timeout=False,
            max_retries=0,
        )
    try:
        with app.connection_for_read(**connection_options) as connection:
            connection.ensure_connection(max_retries=0)
            inspector = app.control.inspect(timeout=REPLY_TIMEOUT, connection=connection)
            for key, invoke in (
                ("registered", inspector.registered),
                ("active", lambda: inspector.active(safe=True)),
                ("reserved", inspector.reserved),
                ("scheduled", inspector.scheduled),
            ):
                try:
                    result = invoke()
                except Exception:
                    # Broker/worker exceptions can include private endpoint details.
                    result = None
                replies[key] = result if isinstance(result, Mapping) else {}
                # Offline or no reply: don't issue three further broadcasts.
                if key == "registered" and not replies[key]:
                    break
    except Exception:
        pass

    worker_sets, counts = {}, {}
    for key, report in replies.items():
        counter: Counter[str] = Counter()
        workers = set()
        for worker, tasks in report.items():
            if not isinstance(tasks, list):
                continue
            workers.add(worker)
            entries = set(filter(_name, tasks)) if key == "registered" else tasks
            for task in entries:
                if key == "registered":
                    name = _name(task)
                else:
                    if key == "scheduled" and isinstance(task, Mapping):
                        task = task.get("request")
                    name = _name(task.get("name")) if isinstance(task, Mapping) else None
                if name:
                    counter[name] += 1
        worker_sets[key] = workers
        counts[key] = dict(counter)
    registered = worker_sets.get("registered", set())
    complete = bool(registered) and all(
        worker_sets.get(key) == registered for key in ("active", "reserved", "scheduled")
    )
    return {
        "status": "reported" if complete else "partial" if registered else "unavailable",
        "workers": len(registered),
        "observed_at": timezone.now(),
        "counts": counts,
        "responded": {key: len(value) for key, value in worker_sets.items()},
    }


def _live_snapshot():
    # Do not cache any raw broker reply; only the redacted aggregate data.
    existing = _snapshot_cache.get(SNAPSHOT_KEY)
    if existing is not None:
        return existing
    result = _snapshot()
    _snapshot_cache.set(SNAPSHOT_KEY, result)
    return result


def task_inventory(*, live=False):
    local = set(_registered_here())
    schedules: dict[str, list[dict[str, Any]]] = {}
    for label, entry in (app.conf.beat_schedule or {}).items():
        name = _name(entry.get("task")) if isinstance(entry, Mapping) else None
        if name:
            schedules.setdefault(name, []).append(
                {
                    "name": label,
                    "timing": _schedule_label(entry.get("schedule")),
                    "queue": _queue(name, entry.get("options")),
                }
            )
    snapshot = _live_snapshot() if live else None
    counts = snapshot["counts"] if snapshot is not None else {}
    responded = snapshot["responded"] if snapshot is not None else {}
    names = set(local) | set(schedules)
    for source in counts.values():
        names.update(source)

    def count(key, name):
        return counts[key].get(name, 0) if responded.get(key) else None

    rows = [
        {
            "name": name,
            "local": name in local,
            "queue": _queue(name),
            "schedules": schedules.get(name, []),
            "workers": count("registered", name),
            "active": count("active", name),
            "reserved": count("reserved", name),
            "scheduled": count("scheduled", name),
        }
        for name in sorted(names)
    ]
    return {"rows": rows, "snapshot": snapshot, "schedule_count": sum(len(entries) for entries in schedules.values())}
