import importlib.util
import json
import sys
import unittest
from ipaddress import IPv4Network
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, ROOT / path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


monitoring = load("staging_monitoring", "deploy/aws/staging_monitoring.py")
discovery = load("discovery", "monitoring/staging/config/discovery.py")
FIELDS = ("family", "containerDefinitions", "volumes")


def task(ip="10.86.0.146", **changes):
    row = {
        "taskArn": "arn:aws:ecs:eu-north-1:123456789012:task/amaris-ecs-staging/" + "a" * 32,
        "taskDefinitionArn": "arn:aws:ecs:eu-north-1:123456789012:task-definition/any-new-name:48",
        "group": f"service:{discovery.SERVICE}",
        "clusterArn": "arn:aws:ecs:eu-north-1:123456789012:cluster/amaris-ecs-staging",
        "lastStatus": "RUNNING",
        "desiredStatus": "RUNNING",
        "healthStatus": "HEALTHY",
        "attachments": [
            {
                "type": "ElasticNetworkInterface",
                "status": "ATTACHED",
                "details": [{"name": "privateIPv4Address", "value": ip}],
            }
        ],
    }
    return {**row, **changes}


def definition():
    box = {"environment": [], "image": "keep"}
    login = {"name": "FLOWER_BASIC_AUTH", "valueFrom": "parameter"}
    return {
        "family": "monitors",
        "revision": 3,
        "volumes": [
            {"name": "config", "host": {"sourcePath": "/old"}},
            {"name": "grafana", "host": {"sourcePath": "/data"}},
        ],
        "containerDefinitions": [
            {**box, "name": "grafana"},
            {**box, "name": "prometheus"},
            {**box, "name": "discovery"},
            {
                **box,
                "name": "flower",
                "environment": [{"name": "AMARIS_FLOWER_BIND", "value": "10.0.0.1"}],
                "secrets": [login],
            },
        ],
    }


class DiscoveryTest(unittest.TestCase):
    networks = (IPv4Network("10.86.0.128/26"),)

    def test_a_renamed_task_definition_is_still_measured(self):
        self.assertEqual(discovery.select_targets([task()], self.networks), ("10.86.0.146",))

    def test_other_services_and_unready_copies_are_not_measured(self):
        for other in (
            task(group="service:other"),
            task(healthStatus="UNKNOWN"),
            task(lastStatus="STOPPED"),
            task(ip="10.99.0.1"),
            task(clusterArn="arn:other"),
        ):
            self.assertEqual(discovery.select_targets([other], self.networks), ())


class StagingMonitoringTest(unittest.TestCase):
    def test_update_keeps_images_and_data_and_can_be_repeated(self):
        old = definition()
        new = monitoring.new_definition(old, "/new", FIELDS)
        self.assertEqual(new["volumes"][0]["host"]["sourcePath"], "/new")
        self.assertEqual(new["volumes"][1], old["volumes"][1])
        self.assertEqual({b["image"] for b in new["containerDefinitions"]}, {"keep"})
        self.assertEqual(new["containerDefinitions"][2]["secrets"][0]["name"], "FLOWER_BASIC_AUTH")
        self.assertTrue(monitoring.differs(old, new))
        self.assertFalse(monitoring.differs(new, monitoring.new_definition(new, "/new", FIELDS)))
        self.assertEqual(old, definition())

    def test_the_outage_alarm_covers_both_release_groups_and_silence(self):
        groups = {name: f"targetgroup/{name}/1" for name in monitoring.TARGET_GROUPS}
        alarm = monitoring.alarm_changes(groups, "app/x/1")["amaris-staging-no-healthy-targets"]
        self.assertEqual(alarm["Metrics"][-1]["Expression"], "FILL(g0, 0) + FILL(g1, 0)")
        self.assertEqual(alarm["TreatMissingData"], "breaching")
        watched = {q["MetricStat"]["Metric"]["Dimensions"][1]["Value"] for q in alarm["Metrics"][:-1]}
        self.assertEqual(watched, set(groups.values()))

    def test_only_complete_measurements_count_as_working(self):
        def output(copies, jobs="up", grafana="OK"):
            rows = [{"labels": {"job": "amaris-staging-django"}, "health": "up"}] * copies
            rows.append({"labels": {"job": "amaris-staging-jobs"}, "health": jobs})
            return json.dumps({"data": {"activeTargets": rows}}) + "\n" + json.dumps({"status": grafana}) + "\n"

        self.assertTrue(monitoring.measured(output(2)))
        for bad in (output(1), output(2, jobs="down"), output(2, grafana="ERROR"), "", "x\ny"):
            self.assertFalse(monitoring.measured(bad))

    def test_the_settings_folder_has_every_file_and_a_stable_name(self):
        self.assertEqual(monitoring.pack(), monitoring.pack())
        rules = (monitoring.CONFIG / "rules.yml").read_text()
        self.assertEqual(rules.count("- alert:"), 6)
        dashboard = json.loads((monitoring.CONFIG / "dashboards/website-and-jobs.json").read_text())
        self.assertTrue(all(p["datasource"]["uid"] == "amaris-prometheus" for p in dashboard["panels"]))


class WebsiteErrorPatternTests(unittest.TestCase):
    def test_it_catches_crashes_but_not_a_normal_release(self):
        pattern = monitoring.PATTERN
        # AWS refuses anything after the closing sign.
        self.assertEqual((pattern[0], pattern[-1], pattern.count("%")), ("%", "%", 2))
        for line in monitoring.CRASHES:
            self.assertRegex(line, pattern.strip("%"))
        self.assertNotRegex(monitoring.NORMAL, pattern.strip("%"))


if __name__ == "__main__":
    unittest.main()
