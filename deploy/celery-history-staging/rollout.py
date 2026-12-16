"""Release the checked staging images while keeping a single Celery Beat."""

import base64
import json
import os
import re
import shlex
import signal
import subprocess
import sys
import time
from pathlib import Path
from uuid import uuid4

import boto3
from botocore.exceptions import ClientError

from build import ACCOUNT, CLUSTER, REGION, STAGING

REPO = "amaris-staging-frontend"
REGISTRY = f"{ACCOUNT}.dkr.ecr.{REGION}.amazonaws.com"
PARAMETER = f"arn:aws:ssm:{REGION}:{ACCOUNT}:parameter/amaris/staging/celery/history-database-url"
POLICY_NAME = "AmarisStagingCeleryHistoryParameterRead"


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def wait(condition, seconds, why):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        result = condition()
        if result:
            return result
        time.sleep(5)
    raise TimeoutError(why)


def add_history_setting(container, workdir):
    require(workdir in {"/app", "/app/backend"}, "Unrecognised backend working directory")
    environment = container.setdefault("environment", [])
    secrets = container.setdefault("secrets", [])
    require(not any(x["name"].startswith("CELERY_HISTORY_") for x in environment + secrets),
            "History configuration is already set on the original task")
    environment.append({"name": "CELERY_HISTORY_CA_FILE", "value": workdir + "/amaris_cms/celery-history-rds-ca.pem"})
    secrets.append({"name": "CELERY_HISTORY_DATABASE_URL", "valueFrom": PARAMETER})


def allow_parameter(iam, role):
    require(role.startswith(f"arn:aws:iam::{ACCOUNT}:role/"), "Unexpected ECS execution role")
    name = role.split("/")[-1]
    try:
        result = iam.simulate_principal_policy(
            PolicySourceArn=role, ActionNames=["ssm:GetParameters"], ResourceArns=[PARAMETER],
        )
        if result["EvaluationResults"][0]["EvalDecision"] == "allowed":
            return
    except ClientError as exc:
        if exc.response["Error"]["Code"] not in {"AccessDenied", "AccessDeniedException"}:
            raise
    desired = {
        "Version": "2012-10-17",
        "Statement": [{"Effect": "Allow", "Action": "ssm:GetParameters", "Resource": PARAMETER}],
    }
    try:
        policy = iam.get_role_policy(RoleName=name, PolicyName=POLICY_NAME)["PolicyDocument"]
        require(policy == desired, "An existing ledger policy differs from the expected staging scope")
    except iam.exceptions.NoSuchEntityException:
        iam.put_role_policy(RoleName=name, PolicyName=POLICY_NAME, PolicyDocument=json.dumps(desired))
    print("ECS_HISTORY_PARAMETER_GRANT scoped=one_staging_parameter", flush=True)


class Release:
    def __init__(self):
        session = boto3.Session(region_name=REGION)
        require(session.client("sts").get_caller_identity()["Account"] == ACCOUNT, "Unexpected staging account")
        self.ecs = session.client("ecs")
        self.ecr = session.client("ecr")
        self.ssm = session.client("ssm")
        self.iam = session.client("iam")
        self.changed = []

    def service(self, name):
        service, = self.ecs.describe_services(cluster=CLUSTER, services=[name])["services"]
        require(service["status"] == "ACTIVE", "Staging service is inactive")
        return service

    def healthy(self, service, revision):
        current = self.service(service["serviceName"])
        count = service["desiredCount"]
        if (
            current["taskDefinition"] != revision or current["desiredCount"] != count
            or current["runningCount"] != count or current["pendingCount"] or len(current["deployments"]) != 1
        ):
            return False
        ids = self.ecs.list_tasks(cluster=CLUSTER, serviceName=service["serviceName"], desiredStatus="RUNNING")["taskArns"]
        if len(ids) != count:
            return False
        tasks = self.ecs.describe_tasks(cluster=CLUSTER, tasks=ids)["tasks"]
        if len(tasks) == count and all(
            t["taskDefinitionArn"] == revision and t["lastStatus"] == "RUNNING"
            and t.get("healthStatus") in {"HEALTHY", "UNKNOWN"} for t in tasks
        ):
            return tasks
        return False

    def candidate_spec(self, part):
        service_name, revision, container_name, old_digest = STAGING[part]
        service = self.service(service_name)
        old = service["taskDefinition"]
        require(old.split("/")[-1] == revision and self.healthy(service, old), "Expected staging revision changed")
        require(service["desiredCount"] == (2 if part == "web" else 1), "Unexpected staging service capacity")
        td = self.ecs.describe_task_definition(taskDefinition=old, include=["TAGS"])
        definition = td["taskDefinition"]
        original, = [c for c in definition["containerDefinitions"] if c["name"] == container_name]
        match = re.fullmatch(rf"{re.escape(REGISTRY)}/([\w./-]+)@{old_digest}", original["image"])
        require(match, "Unexpected rollback image")
        rollback_digest = None
        if not self.ecr.batch_get_image(repositoryName=match[1], imageIds=[{"imageDigest": old_digest}])["images"]:
            require(part != "web", "Original web image is unavailable for rollback")
            tag = os.environ[f"CELERY_HISTORY_{part.upper()}_ROLLBACK_TAG"]
            recovery, = self.ecr.batch_get_image(repositoryName=REPO, imageIds=[{"imageTag": tag}])["images"]
            rollback_digest = recovery["imageId"]["imageDigest"]
            require(re.fullmatch(r"sha256:[a-f0-9]{64}", rollback_digest), "Recovery image digest is invalid")
        digest = os.environ[f"CELERY_HISTORY_{part.upper()}_DIGEST"]
        tag = os.environ[f"CELERY_HISTORY_{part.upper()}_TAG"]
        require(re.fullmatch(r"sha256:[a-f0-9]{64}", digest), "Unverified candidate digest")
        candidate, = self.ecr.describe_images(repositoryName=REPO, imageIds=[{"imageTag": tag}])["imageDetails"]
        require(candidate["imageDigest"] == digest, "Candidate ECR tag differs from the verified digest")
        return service, td, digest, rollback_digest

    def probe(self, task, name, digest, mode="connection", test_id=""):
        instance, = self.ecs.describe_container_instances(
            cluster=CLUSTER, containerInstances=[task["containerInstanceArn"]],
        )["containerInstances"]
        container, = [c for c in task["containers"] if c["name"] == name]
        require(container.get("imageDigest") == digest and re.fullmatch(r"[a-f0-9]{64}", container["runtimeId"]),
                "Expected worker image is not running")
        data = base64.b64encode(Path(__file__).with_name("worker_probe.py").read_bytes()).decode("ascii")
        command = (
            f"printf '%s' {data} | base64 -d | timeout --kill-after=2 22 docker exec "
            f"-e CELERY_HISTORY_PROBE_MODE={shlex.quote(mode)} "
            f"-e CELERY_HISTORY_SMOKE_TASK_ID={shlex.quote(test_id)} -i {container['runtimeId']} python -"
        )
        host = instance["ec2InstanceId"]
        command_id = self.ssm.send_command(
            InstanceIds=[host], DocumentName="AWS-RunShellScript", TimeoutSeconds=35,
            Comment="Private Celery RDS connection check",
            Parameters={"commands": [command], "executionTimeout": ["27"]},
        )["Command"]["CommandId"]

        def poll():
            try:
                result = self.ssm.get_command_invocation(CommandId=command_id, InstanceId=host)
            except self.ssm.exceptions.InvocationDoesNotExist:
                return False
            if result["Status"] in {"Pending", "InProgress", "Delayed"}:
                return False
            for line in result["StandardOutputContent"].splitlines():
                if re.fullmatch(r"CELERY_HISTORY_WORKER_(?:OK|ERROR|PENDING) [A-Za-z0-9_]+", line):
                    print(line, flush=True)
            require(result["Status"] == "Success", "Worker RDS checks failed")
            return result

        status = wait(poll, 52, "Worker RDS check timed out")
        return "CELERY_HISTORY_WORKER_OK" in status["StandardOutputContent"]

    def worker(self, part, original):
        service, td, digest, rollback_digest = original
        old = service["taskDefinition"]
        config = service["deploymentConfiguration"]
        require(
            service["deploymentController"]["type"] == "ECS"
            and config.get("strategy", "ROLLING") == "ROLLING",
            "Unexpected worker deployment strategy",
        )
        members = self.ecs.meta.service_model.operation_model("RegisterTaskDefinition").input_shape.members
        spec = {k: value for k, value in td["taskDefinition"].items() if k in members}
        if td.get("tags"):
            spec["tags"] = [tag for tag in td["tags"] if not tag["key"].startswith("aws:")]
        name = STAGING[part][2]
        container, = [c for c in spec["containerDefinitions"] if c["name"] == name]
        rollback_revision = old
        if rollback_digest:
            original_image = container["image"]
            container["image"] = f"{REGISTRY}/{REPO}@{rollback_digest}"
            rollback_revision = self.ecs.register_task_definition(**spec)["taskDefinition"]["taskDefinitionArn"]
            container["image"] = original_image
        add_history_setting(container, "/app")
        container["image"] = f"{REGISTRY}/{REPO}@{digest}"
        candidate = self.ecs.register_task_definition(**spec)["taskDefinition"]["taskDefinitionArn"]
        service_name = service["serviceName"]
        require(self.healthy(service, old), "Another staging worker deployment started")
        self.changed.append((service, rollback_revision, config))
        deployment = dict(config)
        if part == "jobs":
            # The worker runs with embedded Beat; overlap can schedule the same jobs twice.
            deployment.update(minimumHealthyPercent=0, maximumPercent=100)
        self.ecs.update_service(
            cluster=CLUSTER, service=service_name, taskDefinition=candidate, deploymentConfiguration=deployment,
        )

        def started():
            current = self.service(service_name)
            require(current["taskDefinition"] == candidate, "Worker service rolled back or was changed")
            require(not any(s.get("rolloutState") == "FAILED" for s in current["deployments"]),
                    "ECS rejected the worker candidate")
            return self.healthy(service, candidate)

        task, = wait(started, 420, "Candidate worker did not reach steady state")
        require(self.probe(task, name, digest), "No verified RDS connection from candidate worker")
        if deployment != config:
            self.ecs.update_service(cluster=CLUSTER, service=service_name, deploymentConfiguration=config)
        print("CELERY_HISTORY_WORKER_DEPLOYED", part, candidate.split("/")[-1], flush=True)
        return task, name, digest

    def run(self):
        staged = {part: self.candidate_spec(part) for part in STAGING}
        for role in {td["taskDefinition"]["executionRoleArn"] for _, td, _, _ in staged.values()}:
            allow_parameter(self.iam, role)
        try:
            worker = self.worker("jobs", staged["jobs"])
            self.worker("school", staged["school"])
            task_id = f"celery-history-check-{uuid4()}"
            require(self.probe(*worker, mode="publish", test_id=task_id), "Could not publish the isolated Beat test")
            wait(lambda: self.probe(*worker, mode="verify", test_id=task_id), 115,
                 "The scheduled synthetic task did not reach RDS")
            os.environ["CELERY_HISTORY_SMOKE_TASK_ID"] = task_id
            subprocess.run([sys.executable, str(Path(__file__).with_name("web_rollout.py"))], check=True)
        except BaseException:
            for service, old, config in reversed(self.changed):
                name = service["serviceName"]
                rollback = dict(config)
                if name == STAGING["jobs"][0]:
                    rollback.update(minimumHealthyPercent=0, maximumPercent=100)
                try:
                    self.ecs.update_service(cluster=CLUSTER, service=name, taskDefinition=old, deploymentConfiguration=rollback)
                    wait(lambda: self.healthy(service, old), 420, "Original worker did not recover")
                    if rollback != config:
                        self.ecs.update_service(cluster=CLUSTER, service=name, deploymentConfiguration=config)
                    print("CELERY_HISTORY_WORKER_ROLLED_BACK", name, flush=True)
                except Exception as exc:
                    print("CELERY_HISTORY_WORKER_ROLLBACK_ERROR", name, type(exc).__name__, flush=True)
            raise


def interrupt(*_):
    raise SystemExit("Celery history release was interrupted")


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, interrupt)
    Release().run()
