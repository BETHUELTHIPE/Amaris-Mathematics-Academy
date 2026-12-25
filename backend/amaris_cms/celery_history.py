"""Record task lifecycle metadata in a dedicated PostgreSQL database."""

import logging
import time
from urllib.parse import urlencode

from celery.signals import (
    after_task_publish,
    task_failure,
    task_postrun,
    task_prerun,
    task_retry,
    task_revoked,
    task_unknown,
)
from django.core import signing
from django.db import DatabaseError, connections
from django.utils.dateparse import parse_datetime

LOGGER = logging.getLogger(__name__)
ALIAS = "celery_history"
TABLE = "amaris_celery.task_run"
PAGE_SIZE = 50
# After a failed write, skip recording briefly so an outage cannot delay every request and task.
FAILURE_COOLDOWN = 30
_paused_until = 0.0
STATE_ORDER = {
    "QUEUED": 10,
    "STARTED": 20,
    "RETRY": 30,
    "SUCCESS": 40,
    "FAILURE": 40,
    "REVOKED": 40,
    "REJECTED": 30,
    "IGNORED": 40,
}


def record(task_id, task_name, state, attempt=0, *, published=False):
    global _paused_until
    if ALIAS not in connections or not task_id or not task_name or time.monotonic() < _paused_until:
        return
    if not isinstance(task_id, str) or not isinstance(task_name, str) or len(task_id) > 255 or len(task_name) > 255:
        return
    if not isinstance(attempt, int) or not 0 <= attempt <= 2_147_483_647:
        attempt = 0
    conn = connections[ALIAS]
    try:
        conn.close_if_unusable_or_obsolete()
        with conn.cursor() as cursor:
            # A worker may finish before the producer commits the publish signal.
            # Retries use the same id, so compare the retry generation first.
            cursor.execute(
                f"""
                INSERT INTO {TABLE} AS previous (task_id, task_name, state, attempt, state_order)
                VALUES (%s, %s, %s, %s, %s)
                ON CONFLICT (task_id) DO UPDATE SET
                    state = EXCLUDED.state,
                    attempt = EXCLUDED.attempt,
                    state_order = EXCLUDED.state_order,
                    updated_at = statement_timestamp()
                WHERE (previous.attempt, previous.state_order) < (EXCLUDED.attempt, EXCLUDED.state_order)
                """,
                [task_id, task_name, state, attempt, STATE_ORDER["QUEUED" if published else state]],
            )
    except DatabaseError:
        conn.close()
        _paused_until = time.monotonic() + FAILURE_COOLDOWN
        # Database errors can include connection details. Keep tasks running and log a fixed message.
        LOGGER.warning("Could not persist Celery task history to PostgreSQL")


@after_task_publish.connect
def record_publish(sender=None, headers=None, body=None, **kwargs):
    # Celery protocol 2 uses headers, while protocol 1 puts metadata in the body.
    metadata = headers if headers and "id" in headers else body
    if isinstance(metadata, dict):
        retries = metadata.get("retries", 0)
        record(
            metadata.get("id"),
            sender or metadata.get("task"),
            "RETRY" if retries else "QUEUED",
            retries,
            published=True,
        )


@task_prerun.connect
def record_start(sender=None, task_id=None, **kwargs):
    record(task_id, sender.name, "STARTED", sender.request.retries)


@task_retry.connect
def record_retry(sender=None, request=None, **kwargs):
    record(request.id, sender.name, "RETRY", request.retries)


@task_postrun.connect
def record_finish(sender=None, task_id=None, state=None, **kwargs):
    if state in {"SUCCESS", "FAILURE", "REJECTED", "IGNORED"}:
        record(task_id, sender.name, state, sender.request.retries)


@task_failure.connect
def record_failure(sender=None, task_id=None, **kwargs):
    record(task_id, sender.name, "FAILURE", sender.request.retries)


@task_revoked.connect
def record_revoked(request=None, **kwargs):
    record(request.id, request.task, "REVOKED", request.retries)


@task_unknown.connect
def record_unknown(name=None, id=None, message=None, **kwargs):
    record(id, name, "FAILURE", (getattr(message, "headers", None) or {}).get("retries", 0))


def latest_update():
    """When any task was last recorded, or None. Raises DatabaseError when the ledger cannot be read."""
    with connections[ALIAS].cursor() as cursor:
        cursor.execute(f"SELECT max(updated_at) FROM {TABLE}")
        return cursor.fetchone()[0]


def recent_runs(query):
    task_id = query.get("task_id", "").strip()[:255]
    task_name = query.get("task_name", "").strip()[:255]
    state = query.get("run_state", "")
    state = state if state in STATE_ORDER else ""
    page = {
        "status": "disabled",
        "rows": [],
        "state_choices": tuple(STATE_ORDER),
        "task_id": task_id,
        "task_name": task_name,
        "state": state,
        "next_url": "",
    }
    if ALIAS not in connections:
        return page

    filters = {"task_id": task_id, "task_name": task_name, "state": state}
    clauses = [f"{name} = %s" for name, value in filters.items() if value]
    params = [value for value in filters.values() if value]
    token = query.get("history_after", "")
    if token and len(token) <= 1024:
        try:
            updated_at, last_id, previous_filters = signing.loads(token, salt=ALIAS)
            updated_at = parse_datetime(updated_at)
            if updated_at and previous_filters == filters:
                clauses.append("(updated_at, task_id) < (%s, %s)")
                params.extend((updated_at, last_id))
        except (signing.BadSignature, TypeError, ValueError):
            pass

    predicate = "WHERE " + " AND ".join(clauses) if clauses else ""
    try:
        with connections[ALIAS].cursor() as cursor:
            cursor.execute(
                f"""
                SELECT task_id, task_name, state, attempt, first_seen_at, updated_at
                FROM {TABLE} {predicate}
                ORDER BY updated_at DESC, task_id DESC
                LIMIT %s
                """,
                [*params, PAGE_SIZE + 1],
            )
            columns = [column.name for column in cursor.description]
            rows = [dict(zip(columns, row, strict=True)) for row in cursor.fetchall()]
    except DatabaseError:
        return {**page, "status": "unavailable"}
    if len(rows) > PAGE_SIZE:
        last = rows[PAGE_SIZE - 1]
        token = signing.dumps([last["updated_at"].isoformat(), last["task_id"], filters], salt=ALIAS)
        page["next_url"] = (
            "?"
            + urlencode(
                {
                    "task_id": task_id,
                    "task_name": task_name,
                    "run_state": state,
                    "history_after": token,
                    "live": query.get("live", ""),
                }
            )
            + "#task-run-history"
        )
    return {**page, "status": "available", "rows": rows[:PAGE_SIZE]}
