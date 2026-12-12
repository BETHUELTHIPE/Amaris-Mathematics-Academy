"""Synthetic staging canary: never reads learner data or contacts a service."""

import pendulum
from airflow.sdk import dag, task


@dag(dag_id="amaris_ecs_private_health", schedule="* * * * *",
     start_date=pendulum.datetime(2026, 1, 1, tz="UTC"), catchup=False,
     max_active_runs=1, tags=["staging", "synthetic"])
def verify_private_airflow():
    @task
    def smoke():
        return "amaris-airflow-staging-ready"

    smoke()


verify_private_airflow()
