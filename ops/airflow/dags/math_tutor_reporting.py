"""Airflow candidate. Paused by default; never sends e-mail or an XCom payload."""
from datetime import timedelta
import os
from pathlib import Path
import subprocess
import sys

from airflow.sdk import DAG
from airflow.providers.standard.operators.python import PythonOperator
from airflow.timetables.interval import CronDataIntervalTimetable
import pendulum


ANCHOR = pendulum.datetime(2026, 12, 14, 8, tz="Africa/Johannesburg")


def prepare(kind, *, data_interval_start, data_interval_end, dag_run, **kwargs):
    # Manual runs may be scheduled from unexpected timestamps. Validate the anchor and
    # require an explicit scheduled run; CI can call the Django command directly.
    run_type = getattr(dag_run.run_type, "value", dag_run.run_type)
    if run_type != "scheduled":
        raise ValueError("Only scheduled report intervals are supported.")
    days = 14 if kind == "progress" else 1
    end = data_interval_end.in_timezone("Africa/Johannesburg")
    if end.time() != ANCHOR.time():
        raise ValueError("Reporting interval is not aligned to 08:00 SAST.")
    elapsed_days = (end.date() - ANCHOR.date()).days
    if elapsed_days < days:
        return
    if elapsed_days % days != 0:
        # Cron supplies a stable local daily clock; progress is due every 14 days.
        return
    start = end - timedelta(days=days)
    root = Path(os.environ["AMARIS_DJANGO_BACKEND_DIR"]).resolve(strict=True)
    args = [
        sys.executable, str(root / "manage.py"), "prepare_math_tutor_reports",
        "--kind", kind, "--start", start.isoformat(), "--end", end.isoformat(),
    ]
    if os.environ.get("AMARIS_MATH_TUTOR_REPORT_ARCHIVE") == "1":
        args.append("--archive")
    subprocess.run(args, cwd=root, check=True, timeout=1200)


def reporting_dag(kind):
    with DAG(
        dag_id=f"amaris_math_tutor_{kind}_v1",
        start_date=ANCHOR,
        schedule=CronDataIntervalTimetable("0 8 * * *", timezone="Africa/Johannesburg"),
        catchup=False,
        is_paused_upon_creation=True,
        max_active_runs=1,
        default_args={"retries": 2, "retry_delay": timedelta(minutes=10)},
        tags=["amaris", "student-private"],
    ) as dag:
        PythonOperator(
            task_id="prepare_private_archive",
            python_callable=prepare,
            op_kwargs={"kind": kind},
            do_xcom_push=False,
            show_return_value_in_logs=False,
            execution_timeout=timedelta(minutes=25),
        )
    return dag


math_tutor_progress = reporting_dag("progress")
math_tutor_support = reporting_dag("support")
