"""Paused classroom consistency audit; never the source of user-facing real-time state."""
from datetime import timedelta
import os
from pathlib import Path
import subprocess
import sys

from airflow.providers.standard.operators.python import PythonOperator
from airflow.sdk import DAG
from airflow.timetables.interval import CronDataIntervalTimetable
import pendulum


def reconcile(*, data_interval_end, dag_run, **_):
    kind = getattr(dag_run.run_type, "value", dag_run.run_type)
    if kind != "scheduled":
        raise ValueError("Only scheduled Classroom audit runs are accepted.")
    root = Path(os.environ["AMARIS_DJANGO_BACKEND_DIR"]).resolve(strict=True)
    subprocess.run(
        [sys.executable, str(root / "manage.py"), "reconcile_math_activity_workflow", "--end",
         data_interval_end.isoformat()],
        cwd=root, check=True, timeout=110,
    )


def prune_presence(*, dag_run, **_):
    kind = getattr(dag_run.run_type, "value", dag_run.run_type)
    if kind != "scheduled":
        raise ValueError("Only scheduled Classroom cleanup runs are accepted.")
    root = Path(os.environ["AMARIS_DJANGO_BACKEND_DIR"]).resolve(strict=True)
    subprocess.run(
        [sys.executable, str(root / "manage.py"), "prune_math_tutor_presence"],
        cwd=root, check=True, timeout=60,
    )


def audit_viewing(*, dag_run, **_):
    if getattr(dag_run.run_type, "value", dag_run.run_type) != "scheduled":
        raise ValueError("Only scheduled Classroom audit runs are accepted.")
    root = Path(os.environ["AMARIS_DJANGO_BACKEND_DIR"]).resolve(strict=True)
    subprocess.run([sys.executable, str(root / "manage.py"), "audit_math_lesson_watch"],
                   cwd=root, check=True, timeout=110)


with DAG(
    dag_id="amaris_math_classroom_workflow_v1",
    schedule=CronDataIntervalTimetable("*/15 * * * *", timezone="Africa/Johannesburg"),
    start_date=pendulum.datetime(2026, 12, 12, tz="Africa/Johannesburg"),
    catchup=False, max_active_runs=1, is_paused_upon_creation=True,
    tags=["amaris", "classroom", "private-monitoring"],
) as math_classroom_workflow:
    PythonOperator(
        task_id="reconcile_student_milestones",
        python_callable=reconcile,
        do_xcom_push=False,
        show_return_value_in_logs=False,
        execution_timeout=timedelta(minutes=2),
    )
    # Independent task: cleanup still runs if the milestone audit alarms.
    PythonOperator(
        task_id="prune_expired_workspace_presence",
        python_callable=prune_presence,
        do_xcom_push=False,
        show_return_value_in_logs=False,
        execution_timeout=timedelta(minutes=2),
    )
    PythonOperator(
        task_id="audit_correction_video_progress",
        task_display_name="STEP · Check correction video and notification evidence",
        python_callable=audit_viewing, do_xcom_push=False, show_return_value_in_logs=False,
        execution_timeout=timedelta(minutes=2),
    )
