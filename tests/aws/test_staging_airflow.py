import importlib.util
import json
import sys
import tempfile
import unittest
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "deploy/aws"))
SPEC = importlib.util.spec_from_file_location("staging_airflow", ROOT / "deploy/aws/staging_airflow.py")
airflow = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(airflow)
FIELDS = ("family", "containerDefinitions", "volumes")


def running():
    """The relay task as it ran before: Airflow's pages only, with its start script on the server."""
    return {
        "family": "relay",
        "revision": 1,
        "volumes": [{"name": "src", "host": {"sourcePath": "/src"}}, {"name": "relay", "host": {"sourcePath": "/r"}}],
        "containerDefinitions": [
            {
                "name": "airflow",
                "image": "old",
                "entryPoint": ["python"],
                "command": ["/test/core.py"],
                "mountPoints": [{"sourceVolume": "src"}],
                "secrets": [{"name": "AMARIS_AIRFLOW_METADATA", "valueFrom": "m"}],
            },
            {"name": "relay", "image": "nginx", "logConfiguration": {"logDriver": "json-file"}},
        ],
    }


def build(spec):
    return airflow.new_definition(spec, FIELDS, "registry", "sha256:new", "sha256:web", "true", "database")


class NewDefinitionTests(unittest.TestCase):
    def setUp(self):
        self.new = build(running())
        self.boxes = {box["name"]: box for box in self.new["containerDefinitions"]}

    def test_one_task_runs_airflow_the_relay_and_the_feeder(self):
        self.assertEqual(list(self.boxes), ["airflow", "relay", "feeder"])
        self.assertNotIn("revision", self.new)
        self.assertEqual({v["name"] for v in self.new["volumes"]}, {"relay", "snapshots"})
        self.assertNotIn("command", self.boxes["airflow"])
        self.assertTrue(self.boxes["airflow"]["image"].endswith("@sha256:new"))
        self.assertEqual(self.boxes["relay"]["image"], "nginx")

    def test_the_relay_waits_for_the_certificate_airflow_makes(self):
        self.assertEqual(self.boxes["relay"]["dependsOn"], [{"containerName": "airflow", "condition": "HEALTHY"}])

    def test_only_the_feeder_gets_the_website_database(self):
        names = {box: [s["name"] for s in self.boxes[box].get("secrets", [])] for box in self.boxes}
        self.assertEqual(names["feeder"], ["AMARIS_RDS_RUNTIME_URL"])
        self.assertEqual(names["airflow"], ["AMARIS_AIRFLOW_METADATA"])
        self.assertEqual(names["relay"], [])
        folders = {
            box: {m["sourceVolume"]: m["readOnly"] for m in self.boxes[box]["mountPoints"]}
            for box in ("airflow", "feeder")
        }
        self.assertEqual(folders, {"airflow": {"relay": False, "snapshots": True}, "feeder": {"snapshots": False}})

    def test_a_second_run_changes_nothing(self):
        self.assertFalse(airflow.differs(self.new, build(json.loads(json.dumps(self.new)))))

    def test_other_containers_are_refused(self):
        spec = running()
        spec["containerDefinitions"].append({"name": "other"})
        with self.assertRaises(airflow.Refused):
            build(spec)


class RoundTests(unittest.TestCase):
    def output(self, names, state="success", moment="2026-12-25T12:03:00Z"):
        return "".join(
            f'"dag_id":"{n}","logical_date"\n"run_after":"{moment}"\n"state":"{state}"\n' for n in sorted(names)
        )

    def test_every_check_must_pass_in_the_same_quarter_hour(self):
        names = airflow.check_names()
        self.assertEqual(len(names), 20)
        since = datetime(2026, 12, 25, 12, 0, tzinfo=UTC)
        first, *rest = sorted(names)
        self.assertTrue(airflow.finished_round(self.output(names), names, since))
        self.assertFalse(airflow.finished_round(self.output(names, "running"), names, since))
        split = self.output(rest) + self.output([first], moment="2026-12-25T12:18:00Z")
        self.assertFalse(airflow.finished_round(split, names, since))
        self.assertTrue(airflow.finished_round(split + self.output([first]), names, since))
        self.assertFalse(airflow.finished_round("", names, since))
        late = datetime(2026, 12, 25, 12, 1, tzinfo=UTC)
        self.assertFalse(airflow.finished_round(self.output(names), names, late), "a round from before the start")


class ImageTests(unittest.TestCase):
    def test_the_name_changes_with_the_files(self):
        with tempfile.TemporaryDirectory() as folder:
            for name in airflow.FILES:
                path = Path(folder) / name
                path.parent.mkdir(exist_ok=True)
                path.write_bytes((airflow.SOURCE / name).read_bytes())
            self.assertEqual(airflow.image_tag(Path(folder)), airflow.image_tag())
            (Path(folder) / "run.py").write_text("changed")
            self.assertNotEqual(airflow.image_tag(Path(folder)), airflow.image_tag())

    def test_the_zoom_setting_follows_the_website(self):
        self.assertEqual(airflow.presence_setting("A=1\nZOOM_TUTOR_PRESENCE_ENABLED=true\n"), "true")
        self.assertEqual(airflow.presence_setting("A=1\n"), "false")


if __name__ == "__main__":
    unittest.main()
