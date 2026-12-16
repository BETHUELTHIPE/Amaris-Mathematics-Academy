import os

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
        if os.environ["CELERY_HISTORY_PROBE_MODE"] == "scheduled":
            found = conn.execute("""
                SELECT 1 FROM amaris_celery.task_run
                WHERE state = 'SUCCESS'
                  AND task_name IN ('content.tasks.publish_scheduled_content', 'content.tasks.deliver_notification_outbox')
                  AND updated_at >= now() - interval '10 minutes'
                LIMIT 1
            """).fetchone()
            if not found:
                print("CELERY_HISTORY_WORKER_PENDING scheduled")
                return
            print("CELERY_HISTORY_WORKER_OK scheduled")
        else:
            print("CELERY_HISTORY_WORKER_OK connection")


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"CELERY_HISTORY_WORKER_ERROR {type(exc).__name__}")
        raise SystemExit(1) from None
