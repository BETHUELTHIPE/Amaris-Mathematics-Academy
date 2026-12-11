"""Refresh both retention dashboards through the private Django handoff."""

import os
from datetime import timedelta
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

import pendulum
from airflow.sdk import dag, task


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def post_to_django(path: str) -> None:
    key = os.environ["AMARIS_CHURN_REFRESH_KEY"]
    target = urlsplit(os.environ["AMARIS_CHURN_REFRESH_URL"])
    if (
        target.scheme != "http"
        or target.hostname != "127.0.0.1"
        or target.username
        or target.password
        or target.path != "/internal/airflow/refresh-churn/"
        or target.query
        or target.fragment
        or len(key) < 32
    ):
        raise ValueError("Churn needs the private loopback refresh configuration.")
    request = Request(
        target._replace(path=path).geturl(),
        data=b"",
        method="POST",
        headers={"X-Amaris-Churn-Key": key, "X-Forwarded-Proto": "https"},
    )
    with build_opener(ProxyHandler({}), NoRedirect()).open(request, timeout=150) as response:
        if response.status != 200:
            raise RuntimeError("Django did not finish the churn task.")


@dag(
    dag_id="amaris_churn",
    schedule="0 */6 * * *",
    start_date=pendulum.datetime(2026, 12, 11, tz="UTC"),
    catchup=False,
    max_active_runs=1,
    tags=["amaris", "retention"],
)
def churn_dashboard():
    @task(retries=2, retry_delay=timedelta(minutes=5), execution_timeout=timedelta(minutes=3), do_xcom_push=False)
    def refresh_dashboards():
        post_to_django("/internal/airflow/refresh-churn/")

    refresh_dashboards()


@dag(
    dag_id="amaris_student_churn_followups",
    schedule="0 9 * * *",
    start_date=pendulum.datetime(2026, 12, 11, tz="Africa/Johannesburg"),
    catchup=False,
    max_active_runs=1,
    tags=["amaris", "retention"],
)
def student_followups():
    @task(retries=2, retry_delay=timedelta(minutes=5), execution_timeout=timedelta(minutes=3), do_xcom_push=False)
    def queue_due_messages():
        post_to_django("/internal/airflow/student-churn-followups/")

    queue_due_messages()


churn_dashboard()
student_followups()
