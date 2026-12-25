"""Run every student and tutor check on a made-up snapshot, with the time Airflow itself passes in.

PYTHONPATH=backend python airflow/tests/check_workflow_audits.py   (needs apache-airflow)
"""

import importlib.util
import json
import tempfile
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pendulum

from ops.shared_airflow.workflow_catalog import CATALOG, STATES

SOURCE = Path(__file__).parents[2] / "backend/ops/shared_airflow/ecs-dags/amaris_workflow_audits.py"
SLOT = datetime(2026, 12, 25, 12, 0, tzinfo=UTC)


def snapshot(observed):
    counts = dict.fromkeys(STATES, 0) | {STATES[0]: 2}
    workflows = {
        role: {name: {"sampled": 2, "stages": [counts] * len(stages)} for name, stages in streams.items()}
        for role, streams in CATALOG.items()
    }
    return {"version": 1, "observed_at": observed.isoformat(), "sample_limit": 100, "workflows": workflows}


def main():
    spec = importlib.util.spec_from_file_location("audits", SOURCE)
    audits = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(audits)
    # Airflow gives its tasks pendulum times. Plain ones hid a fault that failed every check.
    due = pendulum.datetime(2026, 12, 25, 12, 3, tz="UTC")
    with tempfile.TemporaryDirectory() as folder:
        folder = Path(folder)
        file = folder / "snapshot-20261225T1200Z.json"
        file.write_text(json.dumps(snapshot(SLOT + timedelta(seconds=20))))
        done = 0
        for role, streams in CATALOG.items():
            for name, stages in streams.items():
                for index in range(len(stages)):
                    audits.audit_stage(folder, due, role, name, index)
                    done += 1
        for late in (SLOT - timedelta(minutes=1), SLOT + timedelta(minutes=5)):
            file.write_text(json.dumps(snapshot(late)))
            try:
                audits.read_snapshot(folder, due)
            except ValueError:
                continue
            raise SystemExit("A snapshot from another time was accepted")
        file.unlink()
        before, after = (SLOT - timedelta(minutes=1)).isoformat(), (SLOT + timedelta(minutes=1)).isoformat()
        assert audits.missed_while_off(folder, due, after), "A round missed while Airflow was off must be skipped"
        assert not audits.missed_while_off(folder, due, before), "Missing counts must fail while Airflow is on"
        assert not audits.missed_while_off(folder, due, None)
        file.write_text("{}")
        assert not audits.missed_while_off(folder, due, after), "Counts that exist must be checked"
    checks = [value for value in vars(audits).values() if isinstance(value, audits.DAG)]
    assert len({check.dag_id for check in checks}) == sum(len(streams) for streams in CATALOG.values())
    print(f"{done} steps in {sum(map(len, CATALOG.values()))} checks passed")


if __name__ == "__main__":
    main()
