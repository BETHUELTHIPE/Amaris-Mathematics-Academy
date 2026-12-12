"""Disposable Airflow integration fixtures; never load into staging."""
import pendulum
from airflow.sdk import DAG, task


def build(dag_id, fail=False):
    with DAG(
        dag_id, schedule=None, start_date=pendulum.datetime(2020, 1, 1, tz="UTC"),
        catchup=False, is_paused_upon_creation=True,
    ) as dag:
        @task(task_id="validate_observation", do_xcom_push=False)
        def check():
            pass

        @task(do_xcom_push=False)
        def step(failure=False):
            if failure:
                raise ValueError("synthetic chart test failure")

        check() >> step.override(task_id="step_01")() >> step.override(task_id="step_02")(fail)
    return dag


student = build("amaris_student_accounts_watch")
tutor = build("amaris_tutor_live_classes_watch", fail=True)
unlisted = build("private-fixture")
