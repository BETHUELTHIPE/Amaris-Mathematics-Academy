import os
import re
from datetime import timedelta
from urllib.parse import urlsplit

import psycopg


def main():
    url = os.environ["CELERY_HISTORY_DATABASE_URL"]
    with psycopg.connect(
        url, sslmode="verify-full", sslrootcert=os.environ["CELERY_HISTORY_CA_FILE"],
        connect_timeout=3, options="-c statement_timeout=1500",
    ) as conn:
        tls = conn.execute("""
            SELECT current_database(), current_user, ssl
            FROM pg_stat_ssl WHERE pid = pg_backend_pid()
        """).fetchone()
        assert tls == ("amaris_celery_history", "amaris_celery_runtime", True)
        mode = os.environ["CELERY_HISTORY_PROBE_MODE"]
        if mode == "connection":
            print("CELERY_HISTORY_WORKER_OK connection")
            return
        task_id = os.environ["CELERY_HISTORY_SMOKE_TASK_ID"]
        assert re.fullmatch(r"celery-history-check-[a-f0-9-]{36}", task_id)
        if mode == "publish":
            from celery import Celery
            from celery.beat import ScheduleEntry, Scheduler

            broker = os.environ["AMARIS_SHARED_CELERY_BROKER_URL"]
            endpoint = urlsplit(broker)
            assert endpoint.hostname and endpoint.scheme in {"redis", "rediss"} and endpoint.path == "/14"
            with Celery("staging-ledger-smoke", broker=broker, set_as_current=False) as app:
                entry = ScheduleEntry(
                    "staging-ledger-smoke", task="celery.accumulate", schedule=timedelta(seconds=60),
                    options={"task_id": task_id, "ignore_result": True, "queue": "default"}, app=app,
                )
                Scheduler(app=app).apply_async(entry, advance=False)
            print("CELERY_HISTORY_WORKER_OK publish")
        elif mode == "verify":
            found = conn.execute("""
                SELECT state FROM amaris_celery.task_run
                WHERE task_id = %s AND task_name = 'celery.accumulate'
                """, (task_id,)).fetchone()
            print("CELERY_HISTORY_WORKER_OK synthetic" if found == ("SUCCESS",)
                  else "CELERY_HISTORY_WORKER_PENDING synthetic")


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"CELERY_HISTORY_WORKER_ERROR {type(exc).__name__}")
        raise SystemExit(1) from None
