"""Bounded, server-side checks for superuser monitoring consoles.

These checks report only observed availability. They never expose internal
addresses, tokens, session cookies, or a fabricated health result.
"""

import base64
import concurrent.futures
import json
import re
import time
from datetime import timedelta
from functools import lru_cache
from urllib import error as urllib_error
from urllib import parse as urllib_parse
from urllib import request as urllib_request

from django.conf import settings
from django.db import DatabaseError, connections
from django.utils import timezone

TOOL_SPECS = (
    (
        "grafana",
        "Grafana",
        "MONITORING_GRAFANA_URL",
        "/admin/monitoring/grafana/api/health",
    ),
    (
        "prometheus",
        "Prometheus",
        "MONITORING_PROMETHEUS_URL",
        "/admin/monitoring/prometheus/-/healthy",
    ),
    ("flower", "Flower", "MONITORING_FLOWER_URL", "/admin/monitoring/flower/"),
)
TIMEOUT_SECONDS = 1.5
PROBE_MAX_BYTES = 256 * 1024
# Staging runs a task at least every 30 seconds.
HISTORY_MAX_AGE = timedelta(minutes=15)


class NoRedirect(urllib_request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def is_private_monitoring_url(url):
    """Only accept preconfigured service endpoints, not arbitrary URL paths."""
    try:
        parsed = urllib_parse.urlsplit(url)
        return (
            parsed.scheme in ("http", "https")
            and bool(parsed.hostname)
            and bool(re.fullmatch(r"[a-zA-Z0-9_.-]+", parsed.hostname))
            and parsed.username is None
            and parsed.password is None
            and parsed.path in ("", "/")
            and not parsed.query
            and not parsed.fragment
            and parsed.port is not None
            and parsed.port in range(1, 65536)
        )
    except ValueError:
        return False


def _request(url):
    opener = urllib_request.build_opener(NoRedirect())
    headers = {"Accept-Encoding": "identity", "User-Agent": "Amaris-admin-health/1.0"}
    if (
        urllib_parse.urlsplit(url).path.startswith("/admin/monitoring/flower/")
        and settings.MONITORING_FLOWER_BASIC_AUTH
    ):
        token = base64.b64encode(settings.MONITORING_FLOWER_BASIC_AUTH.encode("utf-8")).decode("ascii")
        headers["Authorization"] = f"Basic {token}"
    req = urllib_request.Request(url, headers=headers)
    try:
        response = opener.open(req, timeout=TIMEOUT_SECONDS)
    except urllib_error.HTTPError as exc:
        response = exc
    with response:
        status = response.status
        body = response.read(PROBE_MAX_BYTES)
    return status, body


def _read_json(endpoint, path):
    """The parsed reply, or None when the console did not give a usable one."""
    status, body = _request(endpoint.rstrip("/") + path)
    if status != 200:
        return None
    try:
        return json.loads(body)
    except (ValueError, UnicodeError):
        return None


def _grafana(endpoint):
    source = _read_json(endpoint, "/admin/monitoring/grafana/api/datasources/uid/amaris-prometheus/health")
    if not isinstance(source, dict) or source.get("status") != "OK":
        return "degraded", "Grafana is open but cannot read Prometheus, so its charts are empty."
    return "reachable", ""


def _prometheus(endpoint):
    base = "/admin/monitoring/prometheus/api/v1/"
    reply = _read_json(endpoint, base + "targets?state=active")
    data = reply.get("data") if isinstance(reply, dict) else None
    targets = data.get("activeTargets") if isinstance(data, dict) else None
    if not isinstance(targets, list):
        return "degraded", "Prometheus did not say what it is measuring."
    up = sum(isinstance(target, dict) and target.get("health") == "up" for target in targets)
    if not up:
        return "degraded", "Nothing is being measured, so charts have no new data."
    if up < len(targets):
        return "degraded", f"{len(targets) - up} of {len(targets)} sources are not answering."
    reply = _read_json(endpoint, base + "alerts")
    data = reply.get("data") if isinstance(reply, dict) else None
    alerts = data.get("alerts") if isinstance(data, dict) else None
    if not isinstance(alerts, list):
        return "degraded", "The alert rules cannot be read."
    firing = sorted(
        {
            str(alert.get("annotations", {}).get("summary", "An alert without a description"))[:160]
            for alert in alerts
            if isinstance(alert, dict) and alert.get("state") == "firing"
        }
    )
    return "reachable", f"Alert: {'. '.join(firing)}." if firing else f"{up} sources measured. No alerts now."


def _flower(endpoint):
    workers = _read_json(endpoint, "/admin/monitoring/flower/api/workers?status=true")
    # A responsive Flower UI does not prove any Celery worker is alive.
    # Never expose worker node names or task details on the status page.
    # Flower's status endpoint uses Celery heartbeat expiry. Its default
    # worker-detail endpoint can retain cached entries for offline workers.
    if not isinstance(workers, dict) or not any(value is True for value in workers.values()):
        return "degraded", "No active worker heartbeat verified."
    return "reachable", ""


CHECKS = {"grafana": _grafana, "prometheus": _prometheus, "flower": _flower}


@lru_cache(maxsize=24)
def _probe(tool, endpoint, time_bucket):
    """Return a status and one plain sentence. A console that opens but has no data is not working."""
    del time_bucket
    if not is_private_monitoring_url(endpoint):
        return "invalid_config", ""
    try:
        path = next(path for name, _, _, path in TOOL_SPECS if name == tool)
        status, _ = _request(endpoint.rstrip("/") + path)
        if status != 200:
            return "unavailable", ""
        return CHECKS[tool](endpoint)
    except (KeyError, StopIteration, ValueError, urllib_error.URLError, TimeoutError, OSError):
        return "unavailable", ""


def monitor_statuses():
    enabled = settings.MONITORING_CONSOLE_ENABLED
    bucket = int(time.monotonic() // 30)
    records = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=len(TOOL_SPECS)) as pool:
        for name, title, setting, _ in TOOL_SPECS:
            endpoint = getattr(settings, setting, "")
            configured = bool(enabled and endpoint)
            record = {"name": name, "title": title, "configured": configured, "status": "unconfigured", "note": ""}
            records.append((record, pool.submit(_probe, name, endpoint, bucket) if configured else None))
        for record, future in records:
            if future:
                record["status"], record["note"] = future.result()
    return [record for record, _ in records]


def _task_history():
    from .celery_history import ALIAS, latest_update

    if ALIAS not in connections:
        return "unconfigured", ""
    try:
        latest = latest_update()
    except DatabaseError:
        return "unavailable", "The task history database cannot be read."
    if latest is None:
        return "degraded", "No task has been recorded yet."
    if timezone.now() - latest > HISTORY_MAX_AGE:
        return "degraded", f"Nothing recorded since {timezone.localtime(latest):%d %b %Y, %H:%M}."
    return "reachable", f"Last task recorded at {timezone.localtime(latest):%H:%M}."


def _airflow():
    from .airflow_runs import report, snapshot

    source = snapshot()
    if source["state"] == "disabled":
        return "unconfigured", ""
    if source["state"] != "live":
        return "unavailable", "Airflow's records cannot be read."
    views = [report(source, audience) for audience in ("student", "tutor")]
    total = sum(view["total_registered"] for view in views)
    paused = sum(view["live"]["paused"] for view in views)
    failing = sum(group["attention"] for view in views for group in view["groups"])
    if paused == total:
        return "degraded", f"Connected, but all {total} workflow checks are paused, so none of them run."
    if failing:
        return "degraded", f"{failing} workflow checks need attention."
    return "reachable", f"{total - paused} of {total} workflow checks are switched on."


def record_statuses():
    """The two pages that read a database. Opening them is the only proof that their connection works."""
    rows = (
        ("task-history", "Task history", "admin:amaris_automated_tasks", _task_history),
        ("airflow", "Airflow runs", "admin:amaris_airflow_runs", _airflow),
    )
    records = []
    for name, title, route, check in rows:
        status, note = check()
        if name == "airflow" and status == "unconfigured":
            continue  # Airflow is optional. Do not list it while it is switched off.
        records.append(
            {
                "name": name,
                "title": title,
                "configured": status != "unconfigured",
                "status": status,
                "note": note,
                "route": route,
            }
        )
    return records
