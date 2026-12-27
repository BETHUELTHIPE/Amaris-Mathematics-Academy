import contextlib
import datetime
import importlib.util
import io
import types
import unittest
from pathlib import Path
from unittest import mock

FOLDER = Path(__file__).resolve().parents[2] / "deploy/aws"


def load(name):
    spec = importlib.util.spec_from_file_location(name, FOLDER / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


release = load("release")
probe = load("release_probe")
SITE = release.SITES["staging"]
OLD, NEW, OTHER = ("sha256:" + c * 64 for c in "abc")


def definition(name, revision, containers, image):
    return {
        "taskDefinitionArn": f"{name}:{revision}",
        "revision": revision,
        "status": "ACTIVE",
        "family": name,
        "containerDefinitions": [{"name": c, "image": f"registry/x@{image}", "memory": 100} for c in containers],
    }


class Cloud:
    """A small stand-in for the parts of AWS that a release uses."""

    def __init__(self):
        self.definitions = {
            "web:1": definition("web", 1, ["backend", "frontend"], OLD),
            "jobs:1": definition("jobs", 1, ["celery-worker", "celery-beat"], OLD),
        }
        self.running = {SITE.website: "web:1", SITE.jobs: "jobs:1"}
        self.copies = {SITE.website: ["one", "one"], SITE.jobs: ["one"]}
        self.next = None
        self.history = [{"serviceDeploymentArn": "d0", "status": "SUCCESSFUL"}]
        self.group = "blue"
        self.calls = []
        self.backup = datetime.datetime.now(datetime.UTC)
        self.jobs_healthy = True
        self.stored = []
        self.probe = "PROBE every table can be read\nPROBE PASSED\nsecret-host.example"
        errors = types.SimpleNamespace(
            InvocationDoesNotExist=type("A", (Exception,), {}), ImageAlreadyExistsException=type("B", (Exception,), {})
        )
        self.exceptions = errors
        shape = types.SimpleNamespace(members={"family": 1, "containerDefinitions": 1})
        model = types.SimpleNamespace(operation_model=lambda name: types.SimpleNamespace(input_shape=shape))
        self.meta = types.SimpleNamespace(service_model=model)

    def describe_services(self, cluster, services):
        name, count = services[0], len(self.copies[services[0]])
        hook = {
            "targetType": "PAUSE",
            "lifecycleStages": ["POST_TEST_TRAFFIC_SHIFT"],
            "timeoutConfiguration": {"action": "ROLLBACK"},
        }
        row = {
            "taskDefinition": self.running[name],
            "desiredCount": count,
            "runningCount": count,
            "pendingCount": 0,
            "deployments": [1],
            "deploymentConfiguration": {
                "strategy": "BLUE_GREEN",
                "minimumHealthyPercent": 100,
                "bakeTimeInMinutes": 0,
                "lifecycleHooks": [hook],
            },
            "loadBalancers": [
                {
                    "targetGroupArn": "blue",
                    "advancedConfiguration": {"alternateTargetGroupArn": "green", "productionListenerRule": "rule"},
                }
            ],
        }
        return {"services": [row]}

    def list_tasks(self, cluster, serviceName, desiredStatus):
        rows = [f"{serviceName}/{i}" for i in range(len(self.copies[serviceName]))]
        if serviceName == SITE.website and self.next:
            rows += [f"{serviceName}/new{i}" for i in range(2)]
        return {"taskArns": rows}

    def describe_tasks(self, cluster, tasks):
        out = []
        for arn in tasks:
            name, number = arn.rsplit("/", 1)
            fresh = number.startswith("new")
            version = self.next if fresh else self.running[name]
            healthy = name == SITE.website or self.jobs_healthy or version == "jobs:1"
            out.append(
                {
                    "taskArn": arn,
                    "taskDefinitionArn": version,
                    "healthStatus": "HEALTHY" if healthy else "UNHEALTHY",
                    "containerInstanceArn": "two" if fresh else self.copies[name][int(number)],
                    "attachments": [],
                    "containers": [{"name": "backend", "runtimeId": "f" * 64}],
                }
            )
        return {"tasks": out}

    def describe_task_definition(self, taskDefinition):
        return {"taskDefinition": self.definitions[taskDefinition]}

    def register_task_definition(self, **new):
        arn = f"{new['family']}:2"
        self.definitions[arn] = {**new, "taskDefinitionArn": arn, "revision": 2}
        return {"taskDefinition": self.definitions[arn]}

    def update_service(self, cluster, service, taskDefinition=None, desiredCount=None):
        self.calls.append(("update", service, taskDefinition or desiredCount))
        if desiredCount == 3:
            self.copies[service] = ["one", "one", "two"]
        elif desiredCount == 2:
            self.copies[service] = ["one", "two"]
        elif service == SITE.jobs:
            self.running[service] = taskDefinition
        else:
            self.next = taskDefinition
            self.history.insert(0, {"serviceDeploymentArn": "d1", "status": "IN_PROGRESS"})

    def list_service_deployments(self, **_):
        return {"serviceDeployments": self.history}

    def describe_service_deployments(self, serviceDeploymentArns):
        state = {
            **self.history[0],
            "targetServiceRevision": {"arn": "r"},
            "lifecycleStage": "POST_TEST_TRAFFIC_SHIFT",
            "lifecycleHookDetails": [{"targetType": "PAUSE", "status": "AWAITING_ACTION", "hookId": "h"}],
        }
        return {"serviceDeployments": [state]}

    def describe_service_revisions(self, serviceRevisionArns):
        return {"serviceRevisions": [{"taskDefinition": self.next or self.running[SITE.website]}]}

    def continue_service_deployment(self, **_):
        self.calls.append(("continue",))
        self.history[0]["status"], self.group = "SUCCESSFUL", "green"
        self.running[SITE.website], self.next = self.next, None

    def stop_service_deployment(self, **_):
        self.calls.append(("stop",))
        self.history[0]["status"], self.next = "ROLLBACK_SUCCESSFUL", None

    def describe_rules(self, RuleArns):
        return {"Rules": [{"Actions": [{"Type": "forward", "TargetGroupArn": self.group}]}]}

    def describe_target_health(self, TargetGroupArn):
        return {"TargetHealthDescriptions": [{"TargetHealth": {"State": "healthy"}}] * 2}

    def get_paginator(self, name):
        pages = {
            "list_tasks": [{"taskArns": []}],
            "list_objects_v2": [
                {"Contents": [{"Key": "daily/2026-12-25-staging-rds-1.dump", "LastModified": self.backup}]}
            ],
        }[name]
        return types.SimpleNamespace(paginate=lambda **_: pages)

    def list_container_instances(self, **_):
        return {"containerInstanceArns": ["one"]}

    def describe_container_instances(self, **_):
        host = {
            "containerInstanceArn": "one",
            "ec2InstanceId": "i",
            "agentConnected": True,
            "pendingTasksCount": 0,
            "attributes": [{"name": "ecs.instance-type", "value": "t4g.xlarge"}],
            "remainingResources": [{"name": "MEMORY", "integerValue": 9000}],
        }
        return {"containerInstances": [host]}

    def list_buckets(self):
        return {"Buckets": [{"Name": SITE.backup_bucket + "x"}]}

    def batch_get_image(self, **_):
        return {"images": [{"imageManifest": "m", "imageManifestMediaType": "t"}]}

    def put_image(self, **_):
        pass

    def describe_parameters(self, ParameterFilters):
        return {"Parameters": [{"Name": name} for name in self.stored if name in ParameterFilters[0]["Values"]]}

    def send_command(self, **_):
        return {"Command": {"CommandId": "c"}}

    def get_command_invocation(self, **_):
        passed = "PROBE PASSED" in self.probe
        return {"Status": "Success" if passed else "Failed", "StandardOutputContent": self.probe}


class ReleaseTest(unittest.TestCase):
    def setUp(self):
        self.cloud = Cloud()
        clock = iter(range(0, 10**7, 20))
        for patch in (
            mock.patch.object(release.time, "sleep"),
            mock.patch.object(release.time, "monotonic", lambda: next(clock)),
            mock.patch.object(release.Release, "visit", return_value=200),
        ):
            patch.start()
            self.addCleanup(patch.stop)

    def run_release(self, *words):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            try:
                release.main(list(words), lambda name: self.cloud)
            finally:
                self.output = out.getvalue()

    def go(self):
        self.run_release("release", "staging", "--backend", NEW, "--frontend", OTHER)

    def test_check_changes_nothing(self):
        self.run_release("check", "staging")
        self.assertEqual(self.cloud.calls, [])
        self.assertIn(f"RUNNING backend {OLD}", self.output)

    def test_release_moves_website_then_jobs_and_uses_both_servers(self):
        self.go()
        updates = [c[1:] for c in self.cloud.calls if c[0] == "update"]
        self.assertEqual(
            updates, [(SITE.website, "web:2"), (SITE.jobs, "jobs:2"), (SITE.website, 3), (SITE.website, 2)]
        )
        images = [c["image"] for c in self.cloud.definitions["web:2"]["containerDefinitions"]]
        self.assertEqual(images, [f"registry/x@{NEW}", f"registry/x@{OTHER}"])
        self.assertTrue(all(c["image"].endswith(NEW) for c in self.cloud.definitions["jobs:2"]["containerDefinitions"]))
        self.assertNotIn("secret-host", self.output)

    def test_a_private_setting_is_added_once_it_is_stored_and_only_where_it_belongs(self):
        ((container, setting, parameter),) = SITE.private_settings
        self.cloud.definitions["web:1"]["containerDefinitions"][0]["secrets"] = [{"name": "A", "valueFrom": "a"}]
        self.go()
        backend, frontend = self.cloud.definitions["web:2"]["containerDefinitions"]
        self.assertEqual(backend["secrets"], [{"name": "A", "valueFrom": "a"}])

        self.cloud = Cloud()
        self.cloud.definitions["web:1"]["containerDefinitions"][0]["secrets"] = [
            {"name": "A", "valueFrom": "a"},
            {"name": setting, "valueFrom": "old"},
        ]
        self.cloud.stored = [parameter]
        self.go()
        backend, frontend = self.cloud.definitions["web:2"]["containerDefinitions"]
        self.assertEqual(container, "backend")
        self.assertEqual(
            backend["secrets"], [{"name": "A", "valueFrom": "a"}, {"name": setting, "valueFrom": parameter}]
        )
        self.assertNotIn("secrets", frontend)
        self.assertTrue(all("secrets" not in c for c in self.cloud.definitions["jobs:2"]["containerDefinitions"]))

    def test_the_job_worker_gets_the_websites_upload_storage(self):
        bucket = {"name": "ACADEMY_MEDIA_BUCKET", "value": "new"}
        self.cloud.definitions["web:1"]["containerDefinitions"][0]["environment"] = [
            bucket,
            {"name": "WEBSITE_ONLY", "value": "x"},
        ]
        worker = self.cloud.definitions["jobs:1"]["containerDefinitions"][0]
        worker["environment"] = [{"name": "A", "value": "a"}, {"name": "ACADEMY_MEDIA_BUCKET", "value": "old"}]
        self.go()
        worker, beat = self.cloud.definitions["jobs:2"]["containerDefinitions"]
        self.assertEqual(worker["environment"], [{"name": "A", "value": "a"}, bucket])
        self.assertNotIn("environment", beat)

    def test_page_workers_that_stop_are_started_again(self):
        self.go()
        backend, frontend = self.cloud.definitions["web:2"]["containerDefinitions"]
        self.assertEqual(frontend["command"], ["node", "cluster.mjs"])
        self.assertNotIn("command", backend)

    def test_failed_private_test_keeps_the_running_version(self):
        self.cloud.probe = "PROBE FAILED line 1 a page does not open"
        with self.assertRaises(release.Refused):
            self.go()
        self.assertNotIn(("continue",), self.cloud.calls)
        self.assertIn(("stop",), self.cloud.calls)
        self.assertEqual(self.cloud.running, {SITE.website: "web:1", SITE.jobs: "jobs:1"})

    def test_jobs_go_back_when_unhealthy(self):
        self.cloud.jobs_healthy = False
        with self.assertRaises(release.Refused):
            self.go()
        self.assertEqual(self.cloud.running[SITE.jobs], "jobs:1")

    def test_old_backup_or_same_version_is_refused(self):
        with self.assertRaisesRegex(release.Refused, "already running"):
            self.run_release("release", "staging", "--backend", OLD, "--frontend", OLD)
        self.cloud.backup -= datetime.timedelta(hours=31)
        with self.assertRaisesRegex(release.Refused, "backup"):
            self.go()
        self.assertEqual(self.cloud.calls, [])

    def test_live_website_is_refused_until_it_exists(self):
        with self.assertRaisesRegex(release.Refused, "no servers yet"):
            self.run_release("check", "production")

    def test_database_change_that_breaks_the_running_version_is_found(self):
        def change(*names):
            return types.SimpleNamespace(operations=[type(n, (), {})() for n in names])

        self.assertEqual(probe.taken_away([change("AddField", "RunPython"), change("CreateModel")]), [])
        self.assertEqual(probe.taken_away([change("AddField", "RemoveField")]), ["RemoveField"])


if __name__ == "__main__":
    unittest.main()
