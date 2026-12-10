from copy import deepcopy
from datetime import datetime, timedelta, timezone
import unittest

import staging_post_test_gate as gate

NOW = datetime(2026, 12, 10, tzinfo=timezone.utc)
ARN = "deploy/amber"
REF = "revision/green"
TASK = "task-definition/green:42"
SERVICE = "service/web"
CLUSTER = "cluster/staging"
DIGEST = "sha256:" + "a" * 64
IMAGE = "registry/repo@" + DIGEST


def task(id_, host, ip, ref=TASK):
    return {"taskArn": id_, "taskDefinitionArn": ref, "containerInstanceArn": host, "lastStatus": "RUNNING",
            "desiredStatus": "RUNNING", "healthStatus": "HEALTHY",
            "containers": [{"name": "frontend", "lastStatus": "RUNNING", "healthStatus": "HEALTHY", "imageDigest": DIGEST}],
            "attachments": [{"type": "ElasticNetworkInterface", "status": "ATTACHED",
                             "details": [{"name": "privateIPv4Address", "value": ip}]}]}


class Ecs:
    def __init__(self):
        self.actions = []
        self.revision_refs = []
        self.state = {"serviceDeploymentArn": ARN, "serviceArn": SERVICE, "clusterArn": CLUSTER,
                      "status": "IN_PROGRESS", "lifecycleStage": gate.STAGE,
                      "targetServiceRevision": {"arn": REF, "requestedTaskCount": 2, "runningTaskCount": 2,
                                                "pendingTaskCount": 0},
                      "lifecycleHookDetails": [{"targetType": "PAUSE", "status": "AWAITING_ACTION",
                                                "hookId": "hook-green", "expiresAt": NOW + timedelta(minutes=3),
                                                "timeoutAction": "ROLLBACK"}]}
        self.revision = {"serviceRevisionArn": REF, "serviceArn": SERVICE, "clusterArn": CLUSTER, "taskDefinition": TASK}
        self.image = IMAGE

    def describe_service_deployments(self, serviceDeploymentArns):
        assert serviceDeploymentArns == [ARN]
        return {"serviceDeployments": [deepcopy(self.state)], "failures": []}

    def describe_service_revisions(self, serviceRevisionArns):
        self.revision_refs.append(serviceRevisionArns)
        assert serviceRevisionArns == [REF]
        return {"serviceRevisions": [self.revision], "failures": []}

    def describe_task_definition(self, taskDefinition):
        assert taskDefinition == TASK
        return {"taskDefinition": {"taskDefinitionArn": TASK, "containerDefinitions": [{"name": "frontend", "image": self.image}]}}

    def describe_services(self, **_):
        raise AssertionError("Do not use mutable describe_services task definition as candidate identity")

    def continue_service_deployment(self, **kwargs):
        self.actions.append(kwargs)
        return {"serviceDeploymentArn": ARN}


class Alb:
    def __init__(self):
        self.groups = {"public": "blue", "private": "green"}
        self.ip = {"blue": ["10.0.1.3", "10.0.2.3"], "green": ["10.0.1.5", "10.0.2.5"]}

    def describe_rules(self, RuleArns):
        rule, = RuleArns
        return {"Rules": [{"RuleArn": rule, "Actions": [{"Type": "forward", "TargetGroupArn": self.groups[rule]}]}]}

    def describe_target_health(self, TargetGroupArn):
        return {"TargetHealthDescriptions": [{"TargetHealth": {"State": "healthy"}, "Target": {"Port": 8080, "Id": ip}}
                                             for ip in self.ip[TargetGroupArn]]}


class GateTests(unittest.TestCase):
    def setUp(self):
        self.ecs, self.alb = Ecs(), Alb()
        self.rows = [task("blue-task", "host-a", "10.0.1.3", "task-definition/blue:40"),
                     task("green-1", "host-a", "10.0.1.5"), task("green-2", "host-b", "10.0.2.5")]
        self.smoked = []

    def smoke(self, rows, seconds):
        self.assertEqual(self.ecs.actions, [])
        self.assertEqual({r["taskArn"] for r in rows}, {"green-1", "green-2"})
        self.assertGreater(seconds, 0)
        self.assertLessEqual(seconds, 105)
        self.smoked.append(True)

    def check(self, smoke=None):
        return gate.decide(self.ecs, self.alb, arn=ARN, service_arn=SERVICE, cluster_arn=CLUSTER, task_definition=TASK,
                           image=IMAGE, digest=DIGEST, read_tasks=lambda: deepcopy(self.rows),
                           original_hosts={"host-a", "host-b"}, public_rule="public", test_rule="private",
                           old_group="blue", green_group="green", port=8080, smoke=smoke or self.smoke, now=lambda: NOW)

    def actions(self):
        return [x["action"] for x in self.ecs.actions]

    def test_proves_target_revision_then_smokes_before_exact_continue(self):
        self.assertTrue(self.check())
        self.assertEqual(self.smoked, [True])
        self.assertEqual(self.ecs.revision_refs, [[REF],[REF]])
        self.assertEqual(self.ecs.actions, [{"serviceDeploymentArn": ARN, "hookId": "hook-green", "action": "CONTINUE"}])

    def test_partial_and_wrong_snapshot_never_authorize(self):
        self.ecs.state["lifecycleStage"] = "TEST_TRAFFIC_SHIFT"
        self.assertFalse(self.check())
        self.assertEqual(self.actions(), [])
        self.ecs.state["lifecycleStage"] = gate.STAGE
        self.ecs.revision["taskDefinition"] = "task-definition/unrelated:99"
        with self.assertRaisesRegex(RuntimeError, "Native target revision"):
            self.check()
        self.assertEqual(self.actions(), [])

    def test_image_and_target_mismatches_roll_back_without_smoke(self):
        self.rows[1]["containers"][0]["imageDigest"] = "wrong"
        with self.assertRaisesRegex(RuntimeError, "digest/state"):
            self.check()
        self.assertEqual(self.actions(), ["ROLLBACK"])
        self.assertFalse(self.smoked)

    def test_unknown_frontend_health_still_requires_task_and_http_checks(self):
        self.rows[1]["containers"][0]["healthStatus"] = "UNKNOWN"
        self.assertTrue(self.check())
        self.assertEqual(self.smoked, [True])

    def test_candidate_task_definition_digest_mismatch_rolls_back(self):
        self.ecs.image = "registry/repo:mutable"
        with self.assertRaisesRegex(RuntimeError, "digest-pinned"):
            self.check()
        self.assertEqual(self.actions(), ["ROLLBACK"])

    def test_green_rule_to_wrong_backend_address_rolls_back(self):
        self.alb.ip["green"][0] = "10.0.1.22"
        with self.assertRaisesRegex(RuntimeError, "candidate IP"):
            self.check()
        self.assertEqual(self.actions(), ["ROLLBACK"])

    def test_candidate_probe_failure_rolls_back_without_continuing(self):
        def broken(_, __):
            raise RuntimeError("private readiness failed")
        with self.assertRaisesRegex(RuntimeError, "private readiness"):
            self.check(broken)
        self.assertEqual(self.actions(), ["ROLLBACK"])

    def test_expiring_deadline_never_starts_smoke_or_continues(self):
        self.ecs.state["lifecycleHookDetails"][0]["expiresAt"] = NOW + timedelta(seconds=8)
        with self.assertRaisesRegex(RuntimeError, "Insufficient hook time"):
            self.check()
        self.assertEqual(self.actions(), ["ROLLBACK"])
        self.assertFalse(self.smoked)

    def test_own_hook_replaced_after_smoke_no_continue_no_wrong_rollback(self):
        def changed(_, __):
            self.ecs.state["lifecycleHookDetails"][0]["hookId"] = "elsewhere"
        with self.assertRaisesRegex(RuntimeError, "moved"):
            self.check(changed)
        self.assertEqual(self.actions(), [])

    def test_replaced_task_after_smoke_rolls_back(self):
        def replacement(_, __):
            self.rows[-1]["taskArn"] = "new-unprobed-task"
        with self.assertRaisesRegex(RuntimeError, "smoked candidate tasks changed"):
            self.check(replacement)
        self.assertEqual(self.actions(), ["ROLLBACK"])

    def test_native_hook_not_enabled_for_continue_timeout(self):
        self.ecs.state["lifecycleHookDetails"][0]["timeoutAction"] = "CONTINUE"
        with self.assertRaisesRegex(RuntimeError, "rollback default"):
            self.check()
        self.assertEqual(self.actions(), ["ROLLBACK"])

    def test_guard_single_new_arn_and_terminal_states(self):
        with self.assertRaisesRegex(RuntimeError, "Concurrent"):
            gate.select([{"serviceDeploymentArn": "s1"}, {"serviceDeploymentArn": "s2"}], set())
        self.assertEqual(gate.select([{"serviceDeploymentArn": ARN}], set()), ARN)
        self.ecs.state["status"] = "ROLLBACK_SUCCESSFUL"
        with self.assertRaisesRegex(RuntimeError, "ended"):
            self.check()
        self.assertEqual(self.actions(), [])


if __name__ == "__main__":
    unittest.main()
