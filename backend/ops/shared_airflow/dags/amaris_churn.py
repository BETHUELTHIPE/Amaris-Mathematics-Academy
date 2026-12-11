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
        url = os.environ["AMARIS_CHURN_REFRESH_URL"]
        key = os.environ["AMARIS_CHURN_REFRESH_KEY"]
        target = urlsplit(url)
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
            url,
            data=b"",
            method="POST",
            headers={"X-Amaris-Churn-Key": key, "X-Forwarded-Proto": "https"},
        )
        with build_opener(ProxyHandler({}), NoRedirect()).open(request, timeout=150) as response:
            if response.status != 200:
                raise RuntimeError("Django did not finish the churn refresh.")

    refresh_dashboards()


churn_dashboard()
