"""Read only the three curated views granted to the separate dashboard role."""

import logging
from datetime import timedelta

import psycopg
from django.conf import settings
from django.core.cache import cache
from django.utils import timezone

from ops.shared_airflow.workflow_catalog import CATALOG

from .monitoring_databases import ca_file

logger = logging.getLogger(__name__)
RUN = {"queued": "Queued", "running": "Running", "success": "Succeeded", "failed": "Failed"}
TASK = {
    "success": ("ok", "Passed"),
    "failed": ("bad", "Failed"),
    "upstream_failed": ("bad", "Blocked"),
    "running": ("active", "Running"),
    "queued": ("active", "Queued"),
    "scheduled": ("active", "Scheduled"),
    "up_for_retry": ("active", "Retrying"),
    "skipped": ("muted", "Skipped"),
    "deferred": ("muted", "Deferred"),
    "up_for_reschedule": ("muted", "Rescheduled"),
    "removed": ("muted", "Removed"),
    None: ("muted", "Not started"),
}


def _trusted(dsn):
    """Verify Amazon RDS with a CA file that exists in this image. Other servers keep their own settings."""
    settings_in_dsn = psycopg.conninfo.conninfo_to_dict(dsn)
    if not str(settings_in_dsn.get("host", "")).endswith(".rds.amazonaws.com"):
        return dsn
    return psycopg.conninfo.make_conninfo(
        dsn, sslmode="verify-full", sslrootcert=ca_file(str(settings_in_dsn.get("sslrootcert", "")))
    )


def read_views(dsn):
    with psycopg.connect(
        _trusted(dsn),
        connect_timeout=2,
        options="-c statement_timeout=1500",
    ) as con:
        con.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
        dags = con.execute("SELECT dag_id, paused, run_state, last_run_at FROM airflow_dashboard.dags_v1").fetchall()
        trend = con.execute("SELECT dag_id, hour_at, run_state, total FROM airflow_dashboard.trend_v1").fetchall()
        steps = con.execute("SELECT dag_id, task_id, task_state FROM airflow_dashboard.steps_v1").fetchall()
    return dags, trend, steps


def snapshot():
    now = timezone.now()
    if not settings.AIRFLOW_DASHBOARD_DATABASE_URL:
        return {"state": "disabled"}
    key = "admin:airflow-runs:v1"
    prior = cache.get(key)
    if prior is not None:
        return prior
    try:
        result = {"state": "live", "sampled_at": now, "rows": read_views(settings.AIRFLOW_DASHBOARD_DATABASE_URL)}
        cache.set(key, result, timeout=10)
    except psycopg.Error:
        # Do not log the connection exception: it may contain network or credential information.
        logger.warning("Airflow dashboard read failed")
        result = {"state": "unavailable"}
        cache.set(key, result, timeout=5)
    return result


def report(source, audience):
    result = {"state": source["state"], "audience": audience}
    if source["state"] != "live":
        return result
    sampled_at = source["sampled_at"]
    dag_rows, trend_rows, step_rows = source["rows"]
    dags = {dag: (paused, state, last_at) for dag, paused, state, last_at in dag_rows}
    tasks = {(dag, task): state for dag, task, state in step_rows}
    audience_dags = {
        f"amaris_{audience}_{stream.replace('-', '_')}_watch": (stream, labels)
        for stream, labels in CATALOG[audience].items()
    }
    groups = []
    totals = dict.fromkeys(RUN, 0)
    live = {"running": 0, "queued": 0, "paused": 0}
    end = sampled_at.replace(minute=0, second=0, microsecond=0)
    bins = {end - timedelta(hours=offset): [0, 0] for offset in range(23, -1, -1)}
    for dag, stamp, state, count in trend_rows:
        if dag not in audience_dags or state not in RUN or stamp not in bins:
            continue
        totals[state] += count
        if state in ("success", "failed"):
            bins[stamp][state == "failed"] += count
    for dag, (stream, labels) in audience_dags.items():
        paused, state, last_at = dags.get(dag, (None, None, None))
        if state in ("running", "queued"):
            live[state] += 1
        if paused is True:
            live["paused"] += 1
        stages = [
            (n, label, *TASK.get(tasks.get((dag, f"step_{n:02d}")), ("muted", "Unknown")))
            for n, label in enumerate(labels, start=1)
        ]
        groups.append(
            {
                "label": stream.replace("-", " ").capitalize(),
                "paused": paused,
                "missing": dag not in dags,
                "run_label": RUN.get(state, "No runs yet" if state is None else "Unknown"),
                "last_at": last_at,
                "steps": stages,
                "attention": state == "failed" or any(s[2] == "bad" for s in stages),
                "validation": TASK.get(tasks.get((dag, "validate_observation")), ("muted", "Unknown"))[1],
            }
        )
    peak = max((sum(v) for v in bins.values()), default=0) or 1
    bars = [(at, ok, bad, round(ok * 100 / peak, 2), round(bad * 100 / peak, 2)) for at, (ok, bad) in bins.items()]
    result.update(
        sampled_at=sampled_at,
        groups=groups,
        totals=totals,
        live=live,
        bars=bars,
        total_terminal=totals["success"] + totals["failed"],
        total_registered=len(groups),
    )
    return result
