"""Exercise the actual Airflow SDK DAG contract without real services."""
import importlib.util
from pathlib import Path
from types import SimpleNamespace
from unittest import TestCase, main
from unittest.mock import patch

import pendulum


path = Path(__file__).resolve().parents[1] / "dags" / "math_classroom_workflow.py"
spec = importlib.util.spec_from_file_location("classroom_workflow", path)
workflow = importlib.util.module_from_spec(spec)
spec.loader.exec_module(workflow)


class WorkflowTests(TestCase):
    def test_schedule_is_paused_single_concurrency_and_no_data_in_xcom(self):
        dag = workflow.math_classroom_workflow
        self.assertEqual(dag.max_active_runs, 1)
        self.assertTrue(dag.is_paused_upon_creation)
        self.assertFalse(dag.catchup)
        self.assertFalse(dag.get_task("reconcile_student_milestones").do_xcom_push)

    def test_scheduled_interval_passed_to_private_command_not_used_for_manual_runs(self):
        root = str(Path(__file__).resolve().parents[3] / "backend")
        end = pendulum.datetime(2026, 12, 12, 9, 15, tz="Africa/Johannesburg")
        with patch.dict(workflow.os.environ, {"AMARIS_DJANGO_BACKEND_DIR": root}), patch.object(workflow.subprocess, "run") as run:
            with self.assertRaises(ValueError):
                workflow.reconcile(data_interval_end=end, dag_run=SimpleNamespace(run_type="manual"))
            run.assert_not_called()
            workflow.reconcile(data_interval_end=end, dag_run=SimpleNamespace(run_type="scheduled"))
        self.assertEqual(run.call_args.args[0][-3:], [
            "reconcile_math_activity_workflow", "--end", "2026-12-12T09:15:00+02:00",
        ])

    def test_workspace_cleanup_is_independent_and_logs_only_the_command_result(self):
        task = workflow.math_classroom_workflow.get_task("prune_expired_workspace_presence")
        self.assertFalse(task.do_xcom_push)
        self.assertEqual(task.upstream_task_ids, set())
        root = str(Path(__file__).resolve().parents[3] / "backend")
        with patch.dict(workflow.os.environ, {"AMARIS_DJANGO_BACKEND_DIR": root}), \
                patch.object(workflow.subprocess, "run") as run:
            with self.assertRaises(ValueError):
                workflow.prune_presence(dag_run=SimpleNamespace(run_type="manual"))
            run.assert_not_called()
            workflow.prune_presence(dag_run=SimpleNamespace(run_type="scheduled"))
        self.assertEqual(run.call_args.args[0][-1], "prune_math_tutor_presence")
        self.assertEqual(run.call_args.kwargs["timeout"], 60)


if __name__ == "__main__":
    main()
