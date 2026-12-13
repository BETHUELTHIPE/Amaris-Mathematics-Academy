"""Release one verified Assistant pair to the existing AWS staging web service."""

import copy
import ipaddress
import os
import re
import signal
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

import boto3
from botocore.exceptions import ClientError

ACCOUNT = "110156539003"
REGION = "eu-north-1"
CLUSTER = "amaris-ecs-staging"
WEB = "amaris-web-staging-stateless"
UNCHANGED = ("amaris-staging-singleton-jobs", "amaris-staging-airflow-private")
EXECUTION_ROLE = f"arn:aws:iam::{ACCOUNT}:role/amaris-staging-web-airflow-dashboard-exec"
ASSISTANT_EXECUTION_ROLE = f"arn:aws:iam::{ACCOUNT}:role/amaris-staging-web-assistant-exec"
PARAMETER = f"arn:aws:ssm:{REGION}:{ACCOUNT}:parameter/amaris/aws-staging/assistant/database-url"
REPOSITORY = f"{ACCOUNT}.dkr.ecr.{REGION}.amazonaws.com/amaris-staging-frontend"
BASE_DIGESTS = {
    "backend": "sha256:46b695fbaaa1675cb01fd33f82a8e07202fd06221446ad346931743de6a603d3",
    "frontend": "sha256:2c5864ee075040561e6c4c2a07def26af5fa52809bb836aa232b474e9ecd3621",
    "cms": "sha256:8eb04fe3b385090e9aa02961f77398ad09b6bf33ab07f6669a5bb7acce22c0d3",
}
OPEN_STATES = {"PENDING", "IN_PROGRESS", "ROLLBACK_REQUESTED", "ROLLBACK_IN_PROGRESS", "STOP_REQUESTED"}
HOOK_STAGE = "POST_TEST_TRAFFIC_SHIFT"

ecs, alb, ssm = (boto3.client(service, region_name=REGION) for service in ("ecs", "elbv2", "ssm"))


def services():
    result = ecs.describe_services(cluster=CLUSTER, services=[WEB, *UNCHANGED])
    assert not result["failures"]
    return {item["serviceName"]: item for item in result["services"]}


def counts(service):
    return tuple(service[k] for k in ("desiredCount", "runningCount", "pendingCount"))


def tasks():
    refs = ecs.list_tasks(cluster=CLUSTER, serviceName=WEB, desiredStatus="RUNNING")["taskArns"]
    if not refs:
        return []
    result = ecs.describe_tasks(cluster=CLUSTER, tasks=refs)
    assert not result["failures"]
    return result["tasks"]


def digests(task):
    return {container["name"]: container.get("imageDigest") for container in task["containers"]}


def wait(label, timeout, condition):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        value = condition()
        if value:
            return value
        time.sleep(5)
    raise RuntimeError(f"Timed out waiting for {label}")


def history():
    rows = ecs.list_service_deployments(cluster=CLUSTER, service=WEB, maxResults=12)["serviceDeployments"]
    return {row["serviceDeploymentArn"]: row["status"] for row in rows}


def stable(ref, count, expected, dependencies):
    rows = services()
    for name, snapshot in dependencies.items():
        item = rows[name]
        assert (item["taskDefinition"], item["desiredCount"]) == snapshot
        if counts(item) != (snapshot[1], snapshot[1], 0):
            return False
    item = rows[WEB]
    if item["taskDefinition"] != ref or counts(item) != (count, count, 0):
        return False
    if len(item["deployments"]) != 1 or item["deployments"][0].get("rolloutState") != "COMPLETED":
        return False
    running = tasks()
    return len(running) == count and len({t["containerInstanceArn"] for t in running}) == count and all(
        t["taskDefinitionArn"] == ref and t["lastStatus"] == "RUNNING"
        and t["healthStatus"] == "HEALTHY" and digests(t) == expected
        for t in running
    )


def forwarded_group(rule):
    item, = alb.describe_rules(RuleArns=[rule])["Rules"]
    forward, = [entry for entry in item["Actions"] if entry["Type"] == "forward"]
    if "ForwardConfig" not in forward:
        return forward["TargetGroupArn"]
    group, = [entry["TargetGroupArn"] for entry in forward["ForwardConfig"]["TargetGroups"] if entry.get("Weight", 1)]
    return group


def healthy_targets(group):
    targets = alb.describe_target_health(TargetGroupArn=group)["TargetHealthDescriptions"]
    return {item["Target"]["Id"] for item in targets
            if item["Target"]["Port"] == 8080 and item["TargetHealth"]["State"] == "healthy"}


def public_checks():
    for host in ("16.171.164.5", "51.20.206.175"):
        for path in ("/health/live/", "/ai-guide", "/login"):
            url = f"https://{host}{path}"
            with urllib.request.urlopen(url, timeout=8) as response:
                assert response.status == 200 and response.geturl() == url


def probe(row, seconds):
    backend, = [item for item in row["containers"] if item["name"] == "backend"]
    container = backend["runtimeId"]
    assert re.fullmatch(r"[a-f0-9]{64}", container)
    host, = ecs.describe_container_instances(
        cluster=CLUSTER, containerInstances=[row["containerInstanceArn"]],
    )["containerInstances"]
    assert host["agentConnected"]
    instance = host["ec2InstanceId"]
    source = Path(__file__).with_name("staging_candidate_probe.py").read_text()
    command = f"set -eu\ntimeout --kill-after=2 40 docker exec -i {container} python - <<'ASSISTANT_PROBE'\n{source}\nASSISTANT_PROBE"
    call = ssm.send_command(
        InstanceIds=[instance], DocumentName="AWS-RunShellScript", TimeoutSeconds=35,
        Comment="Validate staging Assistant TLS and rollback-safe synthetic chat before enabling traffic",
        Parameters={"commands": [command], "executionTimeout": ["44"]},
    )["Command"]["CommandId"]

    def result():
        try:
            check = ssm.get_command_invocation(CommandId=call, InstanceId=instance)
        except ClientError as error:
            if error.response["Error"]["Code"] == "InvocationDoesNotExist":
                return None
            raise
        if check["Status"] in {"Pending", "InProgress", "Delayed"}:
            return None
        if check["Status"] != "Success":
            stderr = check.get("StandardErrorContent", "")
            error_types = [name for name in ("OperationalError", "ProgrammingError", "AssertionError", "ImportError")
                           if name in stderr]
            for line in stderr.splitlines():
                if re.fullmatch(r'\s*File "<stdin>", line [0-9]+, in [a-zA-Z_<>]+', line):
                    print(line.strip(), flush=True)
                if re.fullmatch(r"AssertionError: \([0-9]+, '/[a-zA-Z0-9/_.-]+', [0-9]+\)", line):
                    print(line, flush=True)
            raise RuntimeError(f"Private staging check failed ({check['Status']}, {error_types})")
        assert "PASS_ASSISTANT_TLS_AND_PRIVATE_ROLLBACK_SAFE_HISTORY" in check["StandardOutputContent"].splitlines()
        return True

    wait("the private Assistant checks", seconds, result)


def rollout():
    assert boto3.client("sts", region_name=REGION).get_caller_identity()["Account"] == ACCOUNT
    expected = {**BASE_DIGESTS, "frontend": os.environ["FRONT_DIGEST"], "backend": os.environ["BACK_DIGEST"]}
    assert all(re.fullmatch(r"sha256:[a-f0-9]{64}", value) for value in expected.values())
    rows = services()
    current = rows[WEB]
    previous = current["taskDefinition"]
    assert previous.endswith("/amaris-ecs-staging-alb-web:56"), "Staging baseline changed"
    others = {name: (rows[name]["taskDefinition"], rows[name]["desiredCount"]) for name in UNCHANGED}
    assert stable(previous, 2, BASE_DIGESTS, others)
    assert not OPEN_STATES.intersection(history().values())
    assert current.get("placementConstraints") == [{"type": "distinctInstance"}]
    config = current["deploymentConfiguration"]
    assert current["deploymentController"]["type"] == "ECS" and config["strategy"] == "BLUE_GREEN"
    assert config["alarms"]["enable"] and config["alarms"]["rollback"]
    hook, = [h for h in config["lifecycleHooks"] if h.get("targetType") == "PAUSE" and HOOK_STAGE in h["lifecycleStages"]]
    assert hook["timeoutConfiguration"]["action"] == "ROLLBACK"
    targets = boto3.client("application-autoscaling", region_name=REGION).describe_scalable_targets(
        ServiceNamespace="ecs", ResourceIds=[f"service/{CLUSTER}/{WEB}"], ScalableDimension="ecs:service:DesiredCount",
    )
    assert not targets["ScalableTargets"]
    lb, = current["loadBalancers"]
    assert lb["containerName"] == "cms" and lb["containerPort"] == 8080
    mapping = lb["advancedConfiguration"]
    public_rule, test_rule = mapping["productionListenerRule"], mapping["testListenerRule"]
    blue = forwarded_group(public_rule)
    green, = {lb["targetGroupArn"], mapping["alternateTargetGroupArn"]} - {blue}
    assert len(healthy_targets(blue)) == 2

    task = ecs.describe_task_definition(taskDefinition=previous)["taskDefinition"]
    assert task["executionRoleArn"] == EXECUTION_ROLE
    api = ecs.meta.service_model.operation_model("RegisterTaskDefinition").input_shape.members
    updated = copy.deepcopy({key:value for key,value in task.items() if key in api})
    updated["executionRoleArn"] = ASSISTANT_EXECUTION_ROLE
    containers = {c["name"]:c for c in updated["containerDefinitions"]}
    assert set(containers) == set(expected)
    for name in ("frontend", "backend"):
        containers[name]["image"] = f"{REPOSITORY}@{expected[name]}"
    backend = containers["backend"]
    for key in ("environment", "secrets"):
        assert not any(x["name"] == "AMARIS_ASSISTANT_DATABASE_URL" for x in backend.get(key, []))
    backend.setdefault("secrets", []).append({"name":"AMARIS_ASSISTANT_DATABASE_URL", "valueFrom": PARAMETER})
    public_checks()
    target = ecs.register_task_definition(**updated)["taskDefinition"]["taskDefinitionArn"]
    owned = None
    green_started = False
    scaled = False
    baseline = set(history())

    def candidate_state():
        nonlocal owned
        found = set(history()) - baseline
        if not found:
            return None
        assert len(found) == 1
        candidate, = found
        assert owned in (None, candidate)
        state, = ecs.describe_service_deployments(serviceDeploymentArns=[candidate])["serviceDeployments"]
        assert state["serviceArn"] == current["serviceArn"] and state["clusterArn"] == current["clusterArn"]
        revision, = ecs.describe_service_revisions(
            serviceRevisionArns=[state["targetServiceRevision"]["arn"]],
        )["serviceRevisions"]
        assert revision["taskDefinition"] == target and revision["serviceArn"] == current["serviceArn"]
        owned = candidate
        return state

    def during_test():
        state = candidate_state()
        if not state:
            return None
        assert state["status"] in OPEN_STATES
        if state["lifecycleStage"] != HOOK_STAGE:
            return None
        hooks = [x for x in state.get("lifecycleHookDetails", [])
                 if x.get("targetType") == "PAUSE" and x.get("status") == "AWAITING_ACTION"]
        if not hooks:
            return None
        action, = hooks
        row, = [item for item in tasks() if item["taskDefinitionArn"] == target]
        assert row["healthStatus"] == "HEALTHY" and digests(row) == expected
        ip, = [
            d["value"] for a in row["attachments"] if a["type"] == "ElasticNetworkInterface" and a["status"] == "ATTACHED"
            for d in a["details"] if d["name"] == "privateIPv4Address"
        ]
        assert ipaddress.IPv4Address(ip).is_private
        assert forwarded_group(public_rule) == blue and forwarded_group(test_rule) == green
        assert ip not in healthy_targets(blue) and healthy_targets(green) == {ip}
        remaining = (action["expiresAt"] - datetime.now(timezone.utc)).total_seconds()
        assert action["timeoutAction"] == "ROLLBACK" and remaining > 55
        probe(row, min(45, remaining - 12))
        after = candidate_state()
        check, = [x for x in after["lifecycleHookDetails"] if x["hookId"] == action["hookId"]]
        assert after["lifecycleStage"] == HOOK_STAGE and check["status"] == "AWAITING_ACTION"
        assert (check["expiresAt"] - datetime.now(timezone.utc)).total_seconds() > 10
        assert forwarded_group(public_rule) == blue and healthy_targets(green) == {ip}
        ecs.continue_service_deployment(serviceDeploymentArn=owned, hookId=check["hookId"], action="CONTINUE")
        print("ASSISTANT_PRIVATE_NATIVE_HOOK_PASSED", flush=True)
        return True

    def after_shift():
        state = candidate_state()
        if state and state["status"] not in OPEN_STATES | {"SUCCESSFUL"}:
            raise RuntimeError(f"ECS Assistant deployment finished with {state['status']}")
        if state and state.get("lifecycleStage") == "BAKE_TIME":
            public_checks()
        return stable(target, 1, expected, others)

    def interrupted(_signal, _frame):
        raise RuntimeError("Interrupted staging Assistant release")

    signal.signal(signal.SIGTERM, interrupted)
    signal.signal(signal.SIGINT, interrupted)
    try:
        ecs.update_service(cluster=CLUSTER, service=WEB, desiredCount=1)
        scaled = True
        wait("one old target on the existing hosts", 360, lambda: stable(previous, 1, BASE_DIGESTS, others))
        public_checks()
        assert not OPEN_STATES.intersection(history().values())
        baseline = set(history())
        ecs.update_service(cluster=CLUSTER, service=WEB, taskDefinition=target)
        green_started = True
        wait("native Assistant test pause", 660, during_test)
        wait("the blue-green bake and staging checks", max(660, config.get("bakeTimeInMinutes",0) * 60 + 360), after_shift)
        ecs.update_service(cluster=CLUSTER, service=WEB, desiredCount=2)
        wait("two healthy staging Assistant targets", 620, lambda: stable(target, 2, expected, others))
        public_checks()
        for row in tasks():
            probe(row, 55)
        assert services()[WEB]["deploymentConfiguration"] == config
        print("ASSISTANT_STAGE_DEPLOYED_AND_VERIFIED", target.rsplit("/",1)[-1], flush=True)
    except BaseException:
        if scaled:
            live = services()[WEB]
            restore, images = previous, BASE_DIGESTS
            if green_started and live["taskDefinition"] == target:
                state = candidate_state()
                assert state, "Cannot recover a deployment without proving its ownership"
                if state["status"] in {"IN_PROGRESS", "PENDING"}:
                    ecs.stop_service_deployment(serviceDeploymentArn=owned, stopType="ROLLBACK")
                if state["status"] == "SUCCESSFUL":
                    restore, images = target, expected
                else:
                    wait("native rollback to the previous staging revision", 630,
                         lambda: stable(previous, live["desiredCount"], BASE_DIGESTS, others))
            elif live["taskDefinition"] != previous:
                raise RuntimeError("A different staging rollout is active; no concurrent recovery attempted") from None
            ecs.update_service(cluster=CLUSTER, service=WEB, desiredCount=2)
            wait("restoring the two staging replicas", 500, lambda: stable(restore, 2, images, others))
            print("ASSISTANT_STAGE_RECOVERY_RESTORED_TWO_WEB_TARGETS", restore.rsplit("/",1)[-1], flush=True)
        raise


if __name__ == "__main__":
    rollout()
