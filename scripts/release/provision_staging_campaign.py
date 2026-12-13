"""Provision only the approved staging task and a disabled Scheduler schedule."""
import hashlib
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

ACCOUNT = "110156539003"
REGISTRY = f"{ACCOUNT}.dkr.ecr.eu-north-1.amazonaws.com"
ECR = "amaris-staging-frontend"
CLUSTER = "amaris-ecs-staging"
SERVICE = "amaris-web-staging-stateless"
BASE = "sha256:64295c4c8be7ccb37f334d092cadbf1caf248091ea7e82cfb1b99954c5eadfdf"
BUCKET = "amaris-mathematics-academy-media-stage-110156539003-eu-north-1"


class ReleaseError(Exception):
    pass


def call(*cmd, missing=False, timeout=90):
    result = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    if result.returncode:
        err = result.stderr
        for name in ("AccessDenied", "UnauthorizedOperation", "NoSuchEntity", "ResourceNotFound",
                     "RepositoryNotFound", "ImageNotFound", "ValidationError", "InvalidResourceId", "Waiter"):
            if name in err:
                if missing and name in ("ResourceNotFound", "RepositoryNotFound", "ImageNotFound", "ValidationError", "InvalidResourceId"):
                    return None
                raise ReleaseError(f"{' '.join(cmd[:3])}: {name}") from None
        raise ReleaseError(f"{' '.join(cmd[:3])}: command failed") from None
    return result.stdout


def aws(*args, missing=False, timeout=90):
    raw = call("aws", *args, "--output", "json", missing=missing, timeout=timeout)
    return json.loads(raw) if raw and raw.strip() else None


def source():
    service, = aws("ecs", "describe-services", "--cluster", CLUSTER, "--services", SERVICE)["services"]
    assert service["status"] == "ACTIVE" and service["desiredCount"] == service["runningCount"] == 2
    td = aws("ecs", "describe-task-definition", "--task-definition", service["taskDefinition"])["taskDefinition"]
    web, = [c for c in td["containerDefinitions"] if c["name"] == "backend"]
    assert web["image"] == f"{REGISTRY}/{ECR}@{BASE}"
    assert td["networkMode"] == "awsvpc"
    net = service["networkConfiguration"]["awsvpcConfiguration"]
    assert net.get("assignPublicIp", "DISABLED") == "DISABLED" and net["subnets"] and net["securityGroups"]
    secrets = {s["name"]: s["valueFrom"] for s in web.get("secrets", [])}
    log = web.get("logConfiguration", {}).get("options", {}).get("awslogs-group", "")
    roles = (td["executionRoleArn"], td["taskRoleArn"])
    if not all(v.startswith(f"arn:aws:iam::{ACCOUNT}:role/") and "staging" in v for v in roles):
        raise ReleaseError("Existing task roles are not confirmed staging-only.")
    if not log.startswith("/") or "staging" not in log:
        raise ReleaseError("Existing staging CloudWatch log group not confirmed.")
    return net, {
        "ExecutionRoleArn": roles[0], "TaskRoleArn": roles[1], "ExistingStagingLogGroup": log,
    }, secrets


def database_reference(secrets):
    ref = os.getenv("AMARIS_CAMPAIGN_DB_SECRET_ARN") or secrets.get("DATABASE_URL")
    if not ref:
        parameter = "/amaris/staging/campaign/database-url"
        tags = aws("ssm", "list-tags-for-resource", "--resource-type", "Parameter",
                   "--resource-id", parameter, missing=True)
        if any(t["Key"] == "CampaignDatabaseVerified" and t["Value"] == "rls-v1"
               for t in (tags or {}).get("TagList", [])):
            ref = f"arn:aws:ssm:eu-north-1:{ACCOUNT}:parameter{parameter}"
    if not ref:
        raise ReleaseError(
            "The web task uses a bundled runtime secret; a standalone encrypted staging DATABASE_URL "
            "reference is required. No bundled credentials were attached to the campaign task."
        )
    if "staging" not in ref or not ref.startswith((f"arn:aws:ssm:eu-north-1:{ACCOUNT}:parameter/",
                                                   f"arn:aws:secretsmanager:eu-north-1:{ACCOUNT}:secret:")):
        raise ReleaseError("The standalone database secret is not verified staging-scoped.")
    return ref



def stack(name, template, params, named_iam=False):
    result = subprocess.run(
        ["aws", "cloudformation", "deploy", "--region", "eu-north-1", "--stack-name", name,
         "--template-file", template, "--no-fail-on-empty-changeset",
         *(["--capabilities", "CAPABILITY_NAMED_IAM"] if named_iam else []),
         "--parameter-overrides", *(f"{k}={v}" for k, v in params.items())],
        text=True, capture_output=True, timeout=480,
    )
    if result.returncode:
        events = aws("cloudformation", "describe-stack-events", "--stack-name", name, missing=True) or {}
        recent = [e for e in events.get("StackEvents", []) if e.get("ClientRequestToken")
                  == events.get("StackEvents", [{}])[0].get("ClientRequestToken")]
        status = " ".join(f"{e.get('LogicalResourceId')}={e.get('ResourceStatus')}" for e in recent[:14])
        codes = " ".join(x for x in ("AccessDenied", "not authorized", "InsufficientCapabilities", "ROLLBACK")
                         if x in result.stderr or any(x in e.get("ResourceStatusReason", "") for e in recent))
        raise ReleaseError(f"Staging stack {name} did not complete. {status} {codes}")
    value, = aws("cloudformation", "describe-stacks", "--stack-name", name)["Stacks"]
    return {o["OutputKey"]: o["OutputValue"] for o in value.get("Outputs", [])}


def main():
    assert aws("sts", "get-caller-identity")["Account"] == ACCOUNT
    network, params, secrets = source()
    if sys.argv[1:] == ["role"]:
        role = stack("amaris-staging-campaign-role", "deploy/ecs/staging-campaign-role.yml",
                     {k: params[k] for k in ("ExecutionRoleArn", "TaskRoleArn")}, named_iam=True)
        assert role["SchedulerRoleArn"] == f"arn:aws:iam::{ACCOUNT}:role/amaris-staging-campaign-scheduler"
        print("DEDICATED_RESTRICTED_STAGING_SCHEDULER_ROLE_PROVISIONED", flush=True)
        return
    params["DatabaseSecretArn"] = database_reference(secrets)
    if sys.argv[1:] == ["preflight"]:
        print("SOURCE_STAGING_RUNTIME_SECRETS_AND_ROLES_VERIFIED")
        return
    assert sys.argv[1:] == ["deploy-canary"]
    active = aws("scheduler", "get-schedule", "--group-name", "amaris-staging-campaign",
                 "--name", "amaris-staging-fortnightly-campaign", missing=True)
    if active and active.get("State") != "DISABLED":
        raise ReleaseError("An enabled schedule already exists; no infrastructure was changed.")
    tag = os.environ["IMAGE_TAG"]
    assert re.fullmatch("campaign-[0-9a-f]{16}", tag)
    version, = aws("ecr", "describe-images", "--repository-name", ECR, "--image-ids", f"imageTag={tag}")["imageDetails"]
    digest = version["imageDigest"]
    assert re.fullmatch("sha256:[0-9a-f]{64}", digest)
    task = stack("amaris-staging-campaign-task", "deploy/ecs/staging-campaign-task.yml",
                 dict(params, ImageUri=f"{REGISTRY}/{ECR}@{digest}"))
    assert ":task-definition/amaris-staging-campaign:" in task["TaskDefinitionArn"]
    task["SchedulerRoleArn"] = f"arn:aws:iam::{ACCOUNT}:role/amaris-staging-campaign-scheduler"
    stack("amaris-staging-campaign-schedule", "deploy/ecs/staging-campaign-schedule.yml",
          dict(task, EnableSchedule="false", StagingSubnets=",".join(network["subnets"]),
               StagingSecurityGroups=",".join(network["securityGroups"])))
    value = aws("scheduler", "get-schedule", "--group-name", "amaris-staging-campaign",
                "--name", "amaris-staging-fortnightly-campaign")
    assert value["State"] == "DISABLED" and value["Target"]["EcsParameters"]["TaskDefinitionArn"] == task["TaskDefinitionArn"]
    print("DEDICATED_STAGING_TASK_AND_RESTRICTED_SCHEDULER_REGISTERED_DISABLED", flush=True)
    run_id = f"{os.environ['GITHUB_RUN_ID']}-{os.environ['GITHUB_RUN_ATTEMPT']}"
    assert re.fullmatch(r"[0-9]+-[0-9]+", run_id)
    key = "marketing/announcements/aws-v1/" + hashlib.sha256(
        f"amaris-staging-campaign-e2e:{run_id}".encode()).hexdigest()[:32] + ".mp4"
    result = aws("ecs", "run-task", "--cluster", CLUSTER, "--launch-type", "EC2", "--count", "1",
                 "--task-definition", task["TaskDefinitionArn"], "--started-by", "amaris-campaign-ci",
                 "--network-configuration", json.dumps({"awsvpcConfiguration": network}),
                 "--overrides", json.dumps({"containerOverrides": [
                     {"name": "campaign", "command": ["campaign_staging_canary", "--run-id", run_id]}
                 ]}))
    if result.get("failures") or len(result.get("tasks", [])) != 1:
        reasons = [v.get("reason") for v in result.get("failures", [])]
        raise ReleaseError(f"The disposable task could not be placed on existing staging hosts: {reasons}")
    arn = result["tasks"][0]["taskArn"]
    stopped = False
    try:
        for _ in range(54):
            row, = aws("ecs", "describe-tasks", "--cluster", CLUSTER, "--tasks", arn)["tasks"]
            if row["lastStatus"] == "STOPPED":
                stopped = True
                break
            time.sleep(5)
        if not stopped:
            raise ReleaseError("Disposable campaign task timed out; it was stopped.")
        container, = row["containers"]
        if container.get("exitCode") != 0:
            print("Stopped task category:", row.get("stopCode"), "exit:", container.get("exitCode"), flush=True)
            hint = " ".join(x for x in ("AccessDenied", "ResourceInitializationError", "CannotPullContainer")
                            if x in row.get("stoppedReason", ""))
            raise ReleaseError(f"Disposable campaign task failed. {hint}")
        stream = f"campaign/campaign/{arn.split('/')[-1]}"
        for _ in range(10):
            logs = aws("logs", "get-log-events", "--log-group-name", params["ExistingStagingLogGroup"],
                       "--log-stream-name", stream, missing=True)
            if any("STAGING_CAMPAIGN_ECS_RENDER_S3_RANGE_AND_DJANGO_GATE_PASS" in e["message"]
                   for e in (logs or {}).get("events", [])):
                print("REAL_STAGING_CAMPAIGN_RENDER_UPLOAD_RANGE_HIDDEN_AND_ROLLBACK_VERIFIED", flush=True)
                break
            time.sleep(3)
        else:
            raise ReleaseError("Could not verify the staging task success marker in CloudWatch.")
    finally:
        if not stopped:
            aws("ecs", "stop-task", "--cluster", CLUSTER, "--task", arn, "--reason", "Scoped campaign canary cleanup")
        versions = aws("s3api", "list-object-versions", "--bucket", BUCKET, "--prefix", key)
        for entry in versions.get("Versions", []):
            if entry["Key"] == key:
                aws("s3api", "delete-object", "--bucket", BUCKET, "--key", key, "--version-id", entry["VersionId"])
        leftover = aws("s3api", "list-object-versions", "--bucket", BUCKET, "--prefix", key)
        if any(e["Key"] == key for e in leftover.get("Versions", [])):
            raise ReleaseError("Disposable S3 object cleanup could not be verified.")
        print("CANARY_S3_CLEANED_SCHEDULER_STAYS_DISABLED", flush=True)


if __name__ == "__main__":
    try:
        main()
    except ReleaseError as error:
        print(error, file=sys.stderr)
        raise SystemExit(1) from None
