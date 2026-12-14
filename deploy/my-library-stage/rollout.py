"""Release the verified Library images using the existing staging blue-green service."""

import ipaddress
import json
import signal
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, build_opener

import boto3

from deploy import ACCOUNT, CLUSTER, ECR, IMAGES, REGION, REGISTRY, SERVICE, preflight, require

ROLLBACK_TAGS = {
    component: f"my-library-rollback-{component}-49319785275-1" for component in ("backend", "frontend")
}
ORIGINS = ("https://51.20.206.175", "https://16.171.164.5")
PROBE = Path(__file__).with_name("candidate_textbooks.py")
ENV_PROBE = Path(__file__).with_name("staging_runtime_env.py")
PENDING = {"PENDING", "IN_PROGRESS", "ROLLBACK_REQUESTED", "ROLLBACK_IN_PROGRESS"}


def wait_for(label, seconds, check):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        result = check()
        if result:
            return result
        time.sleep(5)
    raise TimeoutError(label)


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *_args, **_kwargs):
        return None


def status(origin, path):
    try:
        with build_opener(NoRedirect()).open(origin + path, timeout=9) as response:
            return response.status
    except HTTPError as response:
        return response.code


def select_origin():
    for origin in ORIGINS:
        try:
            if status(origin, "/health/live/") == 200 and status(origin, "/login") == 200:
                return origin
        except URLError:
            continue
    raise RuntimeError("No known staging HTTPS origin passed the health checks")


def task_ip(task):
    address, = [
        detail["value"]
        for attachment in task["attachments"]
        if attachment["type"] == "ElasticNetworkInterface" and attachment["status"] == "ATTACHED"
        for detail in attachment["details"] if detail["name"] == "privateIPv4Address"
    ]
    require(ipaddress.ip_address(address).is_private, "Staging task IP must be private")
    return address


def candidate_probe(ecs, ssm, row, deadline):
    from botocore.exceptions import ClientError
    import re

    containers = {container["name"]: container for container in row["containers"]}
    for component, (_, digest) in IMAGES.items():
        require(containers[component]["imageDigest"] == digest, "Candidate runtime digest mismatch")
    container = containers["backend"]["runtimeId"]
    require(re.fullmatch(r"[a-f0-9]{64}", container), "Invalid staging backend identifier")
    host, = ecs.describe_container_instances(
        cluster=CLUSTER, containerInstances=[row["containerInstanceArn"]]
    )["containerInstances"]
    require(host["agentConnected"], "Candidate host is disconnected")
    instance = host["ec2InstanceId"]
    source = ENV_PROBE.read_text() + "\n" + PROBE.read_text()
    command = f"timeout --kill-after=2 85 docker exec -i {container} python - <<'LIBRARY_PROBE'\n{source}\nLIBRARY_PROBE"
    request = ssm.send_command(
        InstanceIds=[instance], DocumentName="AWS-RunShellScript", TimeoutSeconds=90,
        Parameters={"commands": [command], "executionTimeout": ["87"]},
        Comment="Verify the private staging textbook download before public traffic moves",
    )["Command"]["CommandId"]
    while datetime.now(timezone.utc) + timedelta(seconds=20) < deadline:
        try:
            invocation = ssm.get_command_invocation(CommandId=request, InstanceId=instance)
        except ClientError as error:
            if error.response["Error"]["Code"] != "InvocationDoesNotExist":
                raise
            time.sleep(3)
            continue
        result = invocation["Status"]
        if result in {"Pending", "InProgress", "Delayed"}:
            time.sleep(3)
            continue
        output = invocation.get("StandardOutputContent", "").splitlines()
        if result != "Success" or "STAGING_PAID_FIXTURE_TEXTBOOK_DOWNLOAD_SHA256_VERIFIED" not in output:
            lines = invocation.get("StandardErrorContent", "").splitlines()
            diagnosis = next((line for line in lines if re.fullmatch(
                r"Candidate Library verification failed phase=[a-z_]+ error=[A-Za-z0-9_]+(?: SQLSTATE=[0-9A-Z]{5})?",
                line,
            )), "")
            raise RuntimeError(f"The private Library candidate check failed ({result}) {diagnosis}")
        for line in output:
            if re.fullmatch(r"STAGING_PUBLISHED_NUMBER_PATTERNS_MATCHES=[0-9]+", line):
                print(line, flush=True)
        return
    raise TimeoutError("The private textbook probe ran out of pause time")


def rollout():
    ecs, service, current_task, bucket, report = preflight()
    old = service["taskDefinition"]
    ecr = boto3.client("ecr", region_name=REGION)
    policy = json.loads(ecr.get_lifecycle_policy(repositoryName=ECR)["lifecyclePolicyText"])
    rules = {tag for rule in policy["rules"] for tag in rule["selection"].get("tagPatternList", [])
             if rule["selection"]["countNumber"] == 1 and rule["selection"]["tagStatus"] == "tagged"}
    require(set(ROLLBACK_TAGS.values()).issubset(rules), "The exact rollback tags lack verified retention")
    old_images = {row["name"]: row["image"].rsplit("@", 1)[-1] for row in current_task["containerDefinitions"]}
    for name, tag in ROLLBACK_TAGS.items():
        restored, = ecr.describe_images(repositoryName=ECR, imageIds=[{"imageTag": tag}])["imageDetails"]
        require(restored["imageDigest"] == old_images[name], f"The {name} rollback image differs from the pinned release")
    require("ContinueServiceDeployment" in ecs.meta.service_model.operation_names,
            "The AWS SDK lacks the native ECS pause operation")
    require([item["type"] for item in service["placementConstraints"]] == ["distinctInstance"],
            "Expected distinct staging task placement")
    allowed_hosts = {row["instance"] for row in report["temporary_hosts"]}
    config = service["deploymentConfiguration"]
    require(1 <= config["bakeTimeInMinutes"] <= 10, "The staging native rollback bake window is not configured")
    lb, = service["loadBalancers"]
    require(lb["containerName"] == "cms" and lb["containerPort"] == 8080, "Unexpected staging load balancer")
    rules = lb["advancedConfiguration"]
    main_rule, test_rule = rules["productionListenerRule"], rules["testListenerRule"]
    require(main_rule != test_rule, "No separate staging test listener rule")
    alb = boto3.client("elbv2", region_name=REGION)
    ssm = boto3.client("ssm", region_name=REGION)
    origin = select_origin()

    def service_now():
        return ecs.describe_services(cluster=CLUSTER, services=[SERVICE])["services"][0]

    def tasks():
        arns = ecs.list_tasks(cluster=CLUSTER, serviceName=SERVICE, desiredStatus="RUNNING")["taskArns"]
        return ecs.describe_tasks(cluster=CLUSTER, tasks=arns)["tasks"] if arns else []

    def group(rule):
        row, = alb.describe_rules(RuleArns=[rule])["Rules"]
        action, = [item for item in row["Actions"] if item["Type"] == "forward"]
        if "ForwardConfig" not in action:
            return action["TargetGroupArn"]
        selected, = [item["TargetGroupArn"] for item in action["ForwardConfig"]["TargetGroups"]
                     if item.get("Weight", 1) > 0]
        return selected

    def healthy(target_group):
        return {
            row["Target"]["Id"]
            for row in alb.describe_target_health(TargetGroupArn=target_group)["TargetHealthDescriptions"]
            if row["TargetHealth"]["State"] == "healthy" and row["Target"]["Port"] == 8080
        }

    def stable(task_definition):
        current = service_now()
        replicas = tasks()
        return (
            (current["taskDefinition"], current["desiredCount"], current["runningCount"], current["pendingCount"])
            == (task_definition, 2, 2, 0)
            and len(current["deployments"]) == 1
            and current["deployments"][0].get("rolloutState") == "COMPLETED"
            and len(replicas) == 2
            and all(row["taskDefinitionArn"] == task_definition and row["healthStatus"] == "HEALTHY" for row in replicas)
        )

    def history():
        return ecs.list_service_deployments(cluster=CLUSTER, service=SERVICE, maxResults=10)["serviceDeployments"]

    old_group = group(main_rule)
    new_group, = {lb["targetGroupArn"], rules["alternateTargetGroupArn"]} - {old_group}
    require(stable(old) and healthy(old_group) == {task_ip(task) for task in tasks()},
            "The two current staging replicas must be healthy before any change")
    require(history()[0]["status"] in {"SUCCESSFUL", "ROLLBACK_SUCCESSFUL"}, "A staging deployment is already active")

    fields = ecs.meta.service_model.operation_model("RegisterTaskDefinition").input_shape.members
    task_spec = {key: value for key, value in current_task.items() if key in fields}
    for container in task_spec["containerDefinitions"]:
        name = container["name"]
        if name in IMAGES:
            container["image"] = f"{REGISTRY}/{ECR}@{IMAGES[name][1]}"
        if name == "backend":
            variables = {env["name"]: env["value"] for env in container.get("environment", [])}
            require(variables.get("AMARIS_MATH_CURRICULUM_BUCKET", bucket) == bucket,
                    "Unexpected staging textbook bucket configuration")
            if "AMARIS_MATH_CURRICULUM_BUCKET" not in variables:
                container.setdefault("environment", []).append({"name": "AMARIS_MATH_CURRICULUM_BUCKET", "value": bucket})
    candidate = ecs.register_task_definition(**task_spec)["taskDefinition"]["taskDefinitionArn"]
    before = {row["serviceDeploymentArn"] for row in history()}

    def owned():
        updates = [row for row in history() if row["serviceDeploymentArn"] not in before]
        if not updates:
            return None
        row, = updates
        state, = ecs.describe_service_deployments(serviceDeploymentArns=[row["serviceDeploymentArn"]])["serviceDeployments"]
        require(state["serviceArn"] == service["serviceArn"], "Unknown staging deployment service")
        revision, = ecs.describe_service_revisions(serviceRevisionArns=[state["targetServiceRevision"]["arn"]])["serviceRevisions"]
        require(revision["taskDefinition"] == candidate, "A concurrent staging release owns the deployment")
        return state

    failed = {"FAILED", "STOPPED", "ROLLBACK_SUCCESSFUL", "ROLLBACK_FAILED", "ROLLBACK_REQUESTED", "ROLLBACK_IN_PROGRESS"}

    def stage_gate():
        state = owned()
        if not state:
            return False
        require(state["status"] not in failed, "The staging candidate entered rollback or failed")
        if state["lifecycleStage"] != "POST_TEST_TRAFFIC_SHIFT":
            return False
        hooks = [hook for hook in state.get("lifecycleHookDetails", [])
                 if hook["targetType"] == "PAUSE" and hook["status"] == "AWAITING_ACTION"]
        if not hooks:
            return False
        hook, = hooks
        require(hook["timeoutAction"] == "ROLLBACK" and
                hook["expiresAt"] - datetime.now(timezone.utc) > timedelta(seconds=125),
                "Not enough time remains in the staging safety pause")
        by_revision = {td: [task for task in tasks() if task["taskDefinitionArn"] == td] for td in (old, candidate)}
        originals, replacements = by_revision[old], by_revision[candidate]
        require(len(originals) == len(replacements) == 2, "Both staging revisions must retain two replicas at the gate")
        require(all(row["healthStatus"] == "HEALTHY" for row in originals + replacements),
                "The staging tasks are not all healthy")
        require(group(main_rule) == old_group and group(test_rule) == new_group,
                "Public staging traffic must remain on its original target group")
        require(healthy(old_group) == {task_ip(task) for task in originals}
                and healthy(new_group) == {task_ip(task) for task in replacements},
                "The live and test target health does not match the verified tasks")
        hosts = ecs.describe_container_instances(
            cluster=CLUSTER, containerInstances=[row["containerInstanceArn"] for row in replacements]
        )["containerInstances"]
        require({host["ec2InstanceId"] for host in hosts} == allowed_hosts,
                "The candidate was not placed on the existing approved release hosts")
        with ThreadPoolExecutor(max_workers=2) as pool:
            checks = [pool.submit(candidate_probe, ecs, ssm, row, hook["expiresAt"]) for row in replacements]
            for check in checks:
                check.result()
        fresh = owned()
        require(fresh["lifecycleStage"] == "POST_TEST_TRAFFIC_SHIFT" and group(main_rule) == old_group,
                "The native stage gate changed during the private checks")
        h, = [row for row in fresh["lifecycleHookDetails"] if row["hookId"] == hook["hookId"]]
        require(h["status"] == "AWAITING_ACTION" and h["expiresAt"] > datetime.now(timezone.utc),
                "The stage pause ended before the release check completed")
        ecs.continue_service_deployment(
            serviceDeploymentArn=fresh["serviceDeploymentArn"], hookId=h["hookId"], action="CONTINUE",
        )
        print("STAGING_PRIVATE_PAID_LIBRARY_GATE_PASSED replicas=2", flush=True)
        return True

    def baked():
        state = owned()
        require(state and state["status"] not in failed, "The staging candidate entered rollback during bake")
        if state["status"] == "SUCCESSFUL" or state.get("lifecycleStage") == "BAKE_TIME":
            require(group(main_rule) == new_group, "Staging traffic did not move to the expected target group")
            require(status(origin, "/health/live/") == 200 and status(origin, "/login") == 200
                    and status(origin, "/dashboard/library/textbooks") == 401,
                    "The staged Library failed the public HTTPS smoke check")
        return state["status"] == "SUCCESSFUL" and stable(candidate)

    def interrupt(_signal, _frame):
        raise RuntimeError("Staging deployment interrupted")

    signal.signal(signal.SIGINT, interrupt)
    signal.signal(signal.SIGTERM, interrupt)
    try:
        ecs.update_service(cluster=CLUSTER, service=SERVICE, taskDefinition=candidate)
        wait_for("native paid student Library pre-traffic checks", 780, stage_gate)
        wait_for("native staging blue-green bake", config["bakeTimeInMinutes"] * 60 + 360, baked)
        print("STAGING_LIBRARY_ROLLOUT_VERIFIED", candidate.rsplit("/", 1)[-1], flush=True)
    except BaseException:
        current = owned()
        if current and current["status"] in PENDING:
            if current["status"] in {"PENDING", "IN_PROGRESS"}:
                ecs.stop_service_deployment(serviceDeploymentArn=current["serviceDeploymentArn"], stopType="ROLLBACK")
            wait_for("the restored two-replica staging rollback", 660, lambda: stable(old) and group(main_rule) == old_group)
            print("STAGING_LIBRARY_NATIVE_ROLLBACK_VERIFIED replicas=2", flush=True)
        raise


if __name__ == "__main__":
    rollout()
