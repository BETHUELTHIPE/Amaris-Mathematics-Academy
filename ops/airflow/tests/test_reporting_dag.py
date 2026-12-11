"""Airflow SDK import and task contract, with no application/network process."""
import importlib.util
from pathlib import Path
from types import SimpleNamespace
from unittest import TestCase, main
from unittest.mock import patch

import pendulum


dag_source = Path(__file__).resolve().parents[1] / "dags" / "math_tutor_reporting.py"
spec = importlib.util.spec_from_file_location("reporting_dag", dag_source)
reporting = importlib.util.module_from_spec(spec)
spec.loader.exec_module(reporting)
scheduled = SimpleNamespace(run_type="scheduled")


class TestDagContract(TestCase):
    def test_both_dags_have_serial_runs_no_backfill_or_xcom(self):
        for dag in (reporting.math_tutor_progress, reporting.math_tutor_support):
            self.assertEqual(dag.max_active_runs, 1)
            self.assertFalse(dag.catchup)
            self.assertFalse(dag.get_task("prepare_private_archive").do_xcom_push)

    def test_14_day_boundary_invokes_real_command_contract(self):
        root = str(Path(__file__).resolve().parents[3] / "backend")
        with patch.dict(reporting.os.environ, {
            "AMARIS_DJANGO_BACKEND_DIR": root,
            "AMARIS_MATH_TUTOR_REPORT_ARCHIVE": "0",
        }), patch.object(reporting.subprocess, "run") as run:
            end = pendulum.datetime(2026, 12, 27, 8, tz="Africa/Johannesburg")
            reporting.prepare("progress", data_interval_start=end.subtract(days=1), data_interval_end=end, dag_run=scheduled)
            run.assert_not_called()
            end = end.add(days=1)
            reporting.prepare("progress", data_interval_start=end.subtract(days=1), data_interval_end=end, dag_run=scheduled)
            run.assert_called_once()
        self.assertEqual(run.call_args.args[0][-7:], [
            "prepare_math_tutor_reports", "--kind", "progress",
            "--start", "2026-12-14T08:00:00+02:00", "--end", "2026-12-28T08:00:00+02:00",
        ])

    def test_manual_run_cannot_prepare_or_release_reports(self):
        with self.assertRaises(ValueError), patch.object(reporting.subprocess, "run") as run:
            reporting.prepare("support", data_interval_start=None, data_interval_end=None,
                              dag_run=SimpleNamespace(run_type="manual"))
        run.assert_not_called()


if __name__ == "__main__":
    main()
