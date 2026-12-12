"""Install versioned read-only views as the Airflow schema owner, not via Django."""
from psycopg import sql
from ops.shared_airflow.workflow_catalog import CATALOG

READER = "amaris_airflow_dashboard_reader"
DAG_IDS = [f"amaris_{role}_{name.replace('-', '_')}_watch" for role, streams in CATALOG.items() for name in streams]


def install_views(owner):
    allowlist = sql.SQL(",").join(map(sql.Literal, DAG_IDS))
    with owner.transaction():
        owner.execute("CREATE SCHEMA IF NOT EXISTS airflow_dashboard")
        owner.execute("REVOKE ALL ON SCHEMA airflow_dashboard FROM PUBLIC")
        owner.execute(sql.SQL("""
            CREATE OR REPLACE VIEW airflow_dashboard.dags_v1 AS
            SELECT d.dag_id, d.is_paused AS paused, latest.state AS run_state, latest.run_after AS last_run_at
            FROM amaris_airflow.dag d
            LEFT JOIN LATERAL (
                SELECT state, run_after FROM amaris_airflow.dag_run
                WHERE dag_id=d.dag_id
                ORDER BY run_after DESC, id DESC LIMIT 1
            ) latest ON TRUE
            WHERE d.dag_id IN ({})
        """).format(allowlist))
        owner.execute(sql.SQL("""
            CREATE OR REPLACE VIEW airflow_dashboard.trend_v1 AS
            SELECT dag_id, date_trunc('hour', run_after, 'UTC') AS hour_at, state AS run_state, count(*) AS total
            FROM amaris_airflow.dag_run
            WHERE dag_id IN ({}) AND run_after >= date_trunc('hour', statement_timestamp(), 'UTC') - interval '23 hours'
            AND run_after <= statement_timestamp()
            GROUP BY 1, 2, 3
        """).format(allowlist))
        owner.execute(sql.SQL("""
            CREATE OR REPLACE VIEW airflow_dashboard.steps_v1 AS
            SELECT d.dag_id, ti.task_id, ti.state AS task_state
            FROM amaris_airflow.dag d
            JOIN LATERAL (
                SELECT run_id FROM amaris_airflow.dag_run
                WHERE dag_id=d.dag_id
                ORDER BY run_after DESC, id DESC LIMIT 1
            ) latest ON TRUE
            JOIN amaris_airflow.task_instance ti
                ON ti.dag_id=d.dag_id AND ti.run_id=latest.run_id AND ti.map_index=-1
            WHERE d.dag_id IN ({}) AND (ti.task_id='validate_observation' OR ti.task_id ~ '^step_0[1-7]$')
        """).format(allowlist))
        reader = sql.Identifier(READER)
        owner.execute(sql.SQL("GRANT USAGE ON SCHEMA airflow_dashboard TO {}").format(reader))
        owner.execute(sql.SQL("""GRANT SELECT ON airflow_dashboard.dags_v1,
                           airflow_dashboard.trend_v1, airflow_dashboard.steps_v1 TO {}""").format(reader))
