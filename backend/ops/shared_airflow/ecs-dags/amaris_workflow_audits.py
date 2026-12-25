"""One read-only DAG per implemented student and tutor workflow. New ones start paused."""

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pendulum
from airflow.sdk import DAG, task

from ops.shared_airflow.workflow_catalog import CATALOG, STATES

ROOT = Path("/run/amaris-workflow-snapshots")
MAX_BYTES = 64 * 1024
SAMPLE_LIMIT = 100


def read_snapshot(directory, interval_end):
    # Airflow passes a pendulum time, which loses its zone in arithmetic after astimezone().
    slot = datetime.fromtimestamp(interval_end.timestamp(), UTC) - timedelta(minutes=3)
    if slot.minute % 15 or slot.second or slot.microsecond:
        raise ValueError("The scheduled run did not resolve to a quarter-hour observation")
    path = directory / ("snapshot-" + slot.strftime("%Y%m%dT%H%MZ") + ".json")
    if path.is_symlink():
        raise ValueError("Snapshot cannot be a symlink")
    with path.open("rb") as stream:
        raw = stream.read(MAX_BYTES + 1)
    if len(raw) > MAX_BYTES:
        raise ValueError("Aggregate snapshot exceeds its size limit")
    data = json.loads(raw)
    if set(data) != {"version", "observed_at", "sample_limit", "workflows"}:
        raise ValueError("Unexpected workflow payload fields")
    if data["version"] != 1 or data["sample_limit"] != SAMPLE_LIMIT:
        raise ValueError("Unexpected snapshot contract")
    observed = datetime.fromisoformat(data["observed_at"])
    if not observed.tzinfo or not slot <= observed < slot + timedelta(minutes=3):
        raise ValueError("Snapshot is stale or outside its intended observation window")
    if set(data["workflows"]) != set(CATALOG):
        raise ValueError("Unexpected workflow audiences")
    for role, streams in CATALOG.items():
        records = data["workflows"][role]
        if set(records) != set(streams):
            raise ValueError("Unexpected workflow names")
        for name, labels in streams.items():
            item = records[name]
            if set(item) != {"sampled", "stages"} or not isinstance(item["stages"], list):
                raise ValueError("Unexpected aggregate workflow fields")
            n = item["sampled"]
            if type(n) is not int or not 0 <= n <= SAMPLE_LIMIT or len(item["stages"]) != len(labels):
                raise ValueError("Wrong sample or stage count")
            for counts in item["stages"]:
                if set(counts) != set(STATES) or any(type(x) is not int or x < 0 for x in counts.values()):
                    raise ValueError("Unexpected stage counters")
                if sum(counts.values()) != n:
                    raise ValueError("Stage counts do not match the sample")
    return data["workflows"]


def audit_stage(directory, interval_end, role, key, index):
    record = read_snapshot(directory, interval_end)[role][key]
    counts = record["stages"][index]
    # Output is composed only of fixed catalog strings and nonnegative aggregate integers.
    print(
        f"STEP {index + 1} · {CATALOG[role][key][index]} | sample={record['sampled']} "
        + " ".join(f"{state}={counts[state]}" for state in STATES)
    )


def make_dag(role, key, labels):
    dag_id = f"amaris_{role}_{key.replace('-', '_')}_watch"
    with DAG(
        dag_id=dag_id,
        dag_display_name=f"{role.capitalize()}: {key.replace('-', ' ')}",
        description=f"Read-only audit of recorded {role} workflow stages: {key}",
        schedule="3,18,33,48 * * * *",
        start_date=pendulum.datetime(2026, 12, 12, tz="UTC"),
        catchup=False,
        is_paused_upon_creation=True,
        max_active_runs=1,
        max_active_tasks=1,
        tags=["amaris", role, "read-only", "workflow-evidence"],
    ) as dag:

        @task(
            task_id="validate_observation",
            task_display_name="Read the newest counts",
            do_xcom_push=False,
            retries=1,
            retry_delay=timedelta(minutes=1),
        )
        def observation(**context):
            read_snapshot(ROOT, context["data_interval_end"])

        @task(do_xcom_push=False)
        def stage(number, **context):
            audit_stage(ROOT, context["data_interval_end"], role, key, number)

        previous = observation()
        for index, label in enumerate(labels):
            item = stage.override(task_id=f"step_{index + 1:02d}", task_display_name=f"STEP {index + 1} · {label}")(
                index
            )
            previous >> item
            previous = item
    return dag


for audience, workflow_types in CATALOG.items():
    for stream, titles in workflow_types.items():
        workflow = make_dag(audience, stream, titles)
        globals()[workflow.dag_id] = workflow
