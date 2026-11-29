"""Prepare immutable staging tracing revisions and validate the existing capacity."""

import json
import os
import re
import sys
from urllib.request import urlopen

import boto3

REGION = "eu-north-1"
ACCOUNT = "110156539003"
CLUSTER = "amaris-ecs-staging"
WEB = "amaris-web-staging-stateless"
JOBS = "amaris-staging-singleton-jobs"
BASE_WEB = "amaris-ecs-staging-alb-web:24"
BASE_JOBS = "amaris-ecs-staging-singleton-jobs:10"
BASE_SHA = "e6b9d3858039aff9f5d1ec78241218421724d1a2"
REPOSITORY = f"{ACCOUNT}.dkr.ecr.{REGION}.amazonaws.com/amaris-staging-frontend"
BASE_IMAGE = REPOSITORY + "@sha256:68e227fe779ea8a871459225d2a93fb9d960374aefed39ab0054dee613c76967"
FRONTEND = REPOSITORY + "@sha256:ad7ca1d547290b8d3c3096769a781bc711a057915020a11d1a0b86596ceec5f7"
HOSTS = {"i-02855f007d15af597", "i-04918fba31c9802e5"}
CELERY_ROLE = "amaris-staging-celery-xray"
WEB_ROLE = "amaris-staging-course-media-MediaTaskRole-H5dYl9GFCupC"
POLICY_NAME = "AmarisStagingXRayWriteSegments"
POLICY = {
    "Version": "2012-10-17",
    "Statement": [{"Effect": "Allow", "Action": "xray:PutTraceSegments", "Resource": "*"}],
}
TRUST = {
    "Version": "2012-10-17",
    "Statement": [{
        "Effect": "Allow",
        "Principal": {"Service": "ecs-tasks.amazonaws.com"},
        "Action": "sts:AssumeRole",
        "Condition": {
            "StringEquals": {"aws:SourceAccount": ACCOUNT},
            "ArnLike": {"aws:SourceArn": f"arn:aws:ecs:{REGION}:{ACCOUNT}:*"},
        },
    }],
}

session = boto3.Session(region_name=REGION)
ecs = session.client("ecs")


def service(name, revision, count):
    state, = ecs.describe_services(cluster=CLUSTER, services=[name])["services"]
    assert state["status"] == "ACTIVE" and state["taskDefinition"].endswith("/" + revision)
    assert state["desiredCount"] == state["runningCount"] == count and state["pendingCount"] == 0
    assert len(state["deployments"]) == 1
    return state


def definition(revision):
    task = ecs.describe_task_definition(taskDefinition=revision)["taskDefinition"]
    assert task["networkMode"] == "awsvpc" and task["runtimePlatform"]["cpuArchitecture"] == "ARM64"
    allowed = ecs.meta.service_model.operation_model("RegisterTaskDefinition").input_shape.members
    return {key: value for key, value in task.items() if key in allowed and value is not None}


def existing_capacity():
    service(WEB, BASE_WEB, 2)
    digest = session.client("ecr").describe_images(
        repositoryName="amaris-staging-frontend",
        imageIds=[{"imageTag": "xray-backend-" + os.environ["BACKEND_SHA"]}],
    )["imageDetails"][0]["imageDigest"]
    assert re.fullmatch(r"sha256:[0-9a-f]{64}", digest)
    jobs_revision(REPOSITORY + "@" + digest)
    arns = ecs.list_container_instances(cluster=CLUSTER, status="ACTIVE")["containerInstanceArns"]
    assert len(arns) == 2, "Expected exactly two original staging hosts"
    hosts = ecs.describe_container_instances(cluster=CLUSTER, containerInstances=arns)["containerInstances"]
    assert {host["ec2InstanceId"] for host in hosts} == HOSTS
    assert all(host["agentConnected"] for host in hosts)
    task = definition(BASE_WEB)
    required = {
        "CPU": sum(container.get("cpu", 0) for container in task["containerDefinitions"]),
        "MEMORY": sum(
            container.get("memoryReservation") or container.get("memory", 0)
            for container in task["containerDefinitions"]
        ),
    }
    # Conservatively account for task-level limits if configured.
    for name, field in (("CPU", "cpu"), ("MEMORY", "memory")):
        required[name] = max(required[name], int(task.get(field) or 0))
    fits = {}
    ec2 = session.client("ec2")
    capacity, = ec2.describe_instance_types(InstanceTypes=["t4g.small"])["InstanceTypes"]
    limit = capacity["NetworkInfo"]["MaximumNetworkInterfaces"]
    instances = {
        row["InstanceId"]: row
        for reservation in ec2.describe_instances(InstanceIds=sorted(HOSTS))["Reservations"]
        for row in reservation["Instances"]
    }
    for host in hosts:
        available = {row["name"]: row.get("integerValue", 0) for row in host["remainingResources"]}
        host_id = host["ec2InstanceId"]
        instance = instances[host_id]
        assert instance["InstanceType"] == "t4g.small" and instance["State"]["Name"] == "running"
        attachments = instance["NetworkInterfaces"]
        eni_slots = limit - len(attachments)
        slots = min(eni_slots, *(available.get(name, 0) // amount for name, amount in required.items() if amount))
        fits[host_id] = slots
        print(f"Existing staging host {host_id} has {slots} overlap slots and {eni_slots} free network interfaces.")
    # Preserve two distinct candidate hosts without weakening placement.
    if any(count < 1 for count in fits.values()):
        print("The existing hosts lack blue-green placement capacity.", flush=True)
        raise SystemExit(42)


def celery_role():
    iam = session.client("iam")
    try:
        role = iam.get_role(RoleName=CELERY_ROLE)["Role"]
    except iam.exceptions.NoSuchEntityException:
        role = iam.create_role(
            RoleName=CELERY_ROLE,
            AssumeRolePolicyDocument=json.dumps(TRUST),
            Tags=[{"Key": "Environment", "Value": "staging"}],
        )["Role"]
    assert role["Arn"] == f"arn:aws:iam::{ACCOUNT}:role/{CELERY_ROLE}"
    assert role["AssumeRolePolicyDocument"] == TRUST
    assert iam.list_attached_role_policies(RoleName=CELERY_ROLE)["AttachedPolicies"] == []
    assert set(iam.list_role_policies(RoleName=CELERY_ROLE)["PolicyNames"]) <= {POLICY_NAME}
    iam.put_role_policy(RoleName=CELERY_ROLE, PolicyName=POLICY_NAME, PolicyDocument=json.dumps(POLICY))
    return role["Arn"]


def tracing_container(container, image, release):
    wrapper = container["entryPoint"]
    assert wrapper[:2] == ["/bin/sh", "-ec"]
    wrapper[2], count = re.subn(r"export RELEASE_GIT_SHA=[0-9a-f]{40}\n", f"export RELEASE_GIT_SHA={release}\n", wrapper[2])
    assert count == 1 and "export PAYSTACK_ENABLED=false" in wrapper[2]
    values = {
        "AMARIS_OTEL_ENABLED": "true",
        "AMARIS_OTEL_DESTINATION": "xray",
        "AMARIS_OTEL_SAMPLE_RATIO": "0.05",
        "OTEL_DEPLOYMENT_ENVIRONMENT": "staging",
        "AWS_REGION": REGION,
    }
    container["environment"] = [
        row for row in container.get("environment", []) if row["name"] not in values
    ] + [{"name": name, "value": value} for name, value in values.items()]
    container["image"] = image


def jobs_revision(image):
    row, = ecs.describe_services(cluster=CLUSTER, services=[JOBS])["services"]
    arn = row["taskDefinition"]
    service(JOBS, arn.rsplit("/", 1)[-1], 1)
    if arn.endswith("/" + BASE_JOBS):
        return None
    task = definition(arn)
    assert task["taskRoleArn"] == f"arn:aws:iam::{ACCOUNT}:role/{CELERY_ROLE}"
    assert {row["name"] for row in task["containerDefinitions"]} == {"celery-worker", "celery-beat"}
    for row in task["containerDefinitions"]:
        assert row["image"] == image
        assert {"name": "AMARIS_OTEL_DESTINATION", "value": "xray"} in row["environment"]
    return arn


def prepare():
    service(WEB, BASE_WEB, 2)
    with urlopen("https://16.171.164.5/health/version/", timeout=12) as response:
        assert json.load(response)["git_sha"] == BASE_SHA
    release = os.environ["BACKEND_SHA"]
    digest = os.environ["BACKEND_DIGEST"]
    assert re.fullmatch(r"[0-9a-f]{40}", release) and re.fullmatch(r"sha256:[0-9a-f]{64}", digest)
    image = REPOSITORY + "@" + digest
    live_jobs = jobs_revision(image)
    web = definition(BASE_WEB)
    assert web["taskRoleArn"] == f"arn:aws:iam::{ACCOUNT}:role/{WEB_ROLE}"
    revisions = {"CANDIDATE_TASK": (web, {"backend"})}
    if not live_jobs:
        jobs = definition(BASE_JOBS)
        assert not jobs.get("taskRoleArn")
        jobs["taskRoleArn"] = celery_role()
        revisions["JOBS_TASK"] = (jobs, {"celery-worker", "celery-beat"})
    for task, expected in revisions.values():
        traced = set()
        for container in task["containerDefinitions"]:
            name = container["name"]
            if name in expected:
                assert container["image"] == BASE_IMAGE
                tracing_container(container, image, release)
                traced.add(name)
            elif container["image"] == BASE_IMAGE:
                assert task is not web and not container.get("essential", True)
                container["image"] = image
            elif name == "frontend":
                assert task is web and container["image"] == FRONTEND
        assert traced == expected
    session.client("iam").put_role_policy(
        RoleName=WEB_ROLE, PolicyName=POLICY_NAME, PolicyDocument=json.dumps(POLICY)
    )
    with open(os.environ["GITHUB_ENV"], "a") as environment:
        if live_jobs:
            environment.write(f"JOBS_ALREADY_RELEASED=true\nJOBS_TASK={live_jobs}\n")
        for variable, (task, _expected) in revisions.items():
            revision = ecs.register_task_definition(**task, tags=[
                {"key": "Environment", "value": "staging"},
                {"key": "Purpose", "value": "xray-correlation"},
                {"key": "ReleaseGitSha", "value": release},
            ])["taskDefinition"]["taskDefinitionArn"]
            print(f"Registered staging tracing task definition {revision.rsplit('/', 1)[-1]}")
            environment.write(f"{variable}={revision}\n")


if __name__ == "__main__":
    assert session.client("sts").get_caller_identity()["Account"] == ACCOUNT
    {"capacity": existing_capacity, "prepare": prepare}[sys.argv[1]]()
