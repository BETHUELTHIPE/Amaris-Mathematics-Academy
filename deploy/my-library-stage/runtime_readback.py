"""Verify private curriculum reads using the existing ECS tasks' runtime role."""

import base64
import re
import time

from botocore.exceptions import ClientError


def verify_runtime(ecs, ssm, cluster, service, task_definition, role, bucket, books, account, region):
    task_arns = ecs.list_tasks(cluster=cluster, serviceName=service, desiredStatus="RUNNING")["taskArns"]
    if len(task_arns) != 2:
        raise RuntimeError("The textbook check requires the two running staging web replicas")
    result = ecs.describe_tasks(cluster=cluster, tasks=task_arns)
    tasks = result["tasks"]
    if result["failures"] or len(tasks) != 2 or any(
        task["lastStatus"] != "RUNNING"
        or task["healthStatus"] != "HEALTHY"
        or task["taskDefinitionArn"] != task_definition
        for task in tasks
    ):
        raise RuntimeError("The pinned staging replicas are not both healthy")

    sample_ids = {
        "caps-caps-mathematics-10-en-learner-pdf",
        "caps-caps-mathematics-12-en-learner-pdf",
    }
    samples = [
        (book["key"], book["bytes"], base64.b64encode(bytes.fromhex(book["sha256"])).decode())
        for book in books if book["id"] in sample_ids and book["key"].startswith("curriculum/v1/")
    ]
    if len(samples) != len(sample_ids):
        raise RuntimeError("The release catalogue is missing a pinned runtime textbook sample")
    role_name = role.rsplit("/", 1)[-1]
    if not re.fullmatch(r"[\w+=,.@-]+", role_name):
        raise RuntimeError("Unexpected staging task role identifier")

    source = f"""
import boto3
session = boto3.Session(region_name={region!r})
identity = session.client("sts").get_caller_identity()
expected_prefix = {f"arn:aws:sts::{account}:assumed-role/{role_name}/"!r}
if identity["Account"] != {account!r} or not identity["Arn"].startswith(expected_prefix):
    raise SystemExit("Unexpected textbook runtime role")
s3 = session.client("s3")
for key, size, checksum in {samples!r}:
    args = dict(Bucket={bucket!r}, Key=key, ExpectedBucketOwner={account!r})
    head = s3.head_object(**args, ChecksumMode="ENABLED")
    if head.get("ChecksumSHA256") != checksum or head.get("ContentLength") != size:
        raise SystemExit("Textbook metadata could not be verified from the runtime")
    response = s3.get_object(**args, Range="bytes=0-4")
    try:
        if response["Body"].read(5) != b"%PDF-":
            raise SystemExit("Textbook range read did not return a PDF")
    finally:
        response["Body"].close()
print("DIRECT_STAGING_TEXTBOOK_RUNTIME_VERIFIED")
"""

    host_arns = [task["containerInstanceArn"] for task in tasks]
    if len(set(host_arns)) != 2:
        raise RuntimeError("The staging replicas must be on distinct ECS hosts")
    hosts = ecs.describe_container_instances(cluster=cluster, containerInstances=host_arns)["containerInstances"]
    online = {host["containerInstanceArn"]: host["ec2InstanceId"] for host in hosts if host["agentConnected"]}
    if set(online) != set(host_arns):
        raise RuntimeError("A staging host is disconnected")

    pending = set()
    for task in tasks:
        backend, = [item for item in task["containers"] if item["name"] == "backend"]
        container = backend["runtimeId"]
        if not re.fullmatch(r"[a-f0-9]{64}", container):
            raise RuntimeError("Unexpected staging runtime identifier")
        instance = online[task["containerInstanceArn"]]
        command = f"timeout --kill-after=2 35 docker exec -i {container} python - <<'TEXTBOOK_PROBE'\n{source}\nTEXTBOOK_PROBE"
        response = ssm.send_command(
            InstanceIds=[instance], DocumentName="AWS-RunShellScript", TimeoutSeconds=50,
            Comment="Verify the staging ECS task role can read both official textbook samples",
            Parameters={"commands": [command], "executionTimeout": ["40"]},
        )
        pending.add((response["Command"]["CommandId"], instance))

    deadline = time.monotonic() + 75
    while pending and time.monotonic() < deadline:
        for command_id, instance in tuple(pending):
            try:
                invocation = ssm.get_command_invocation(CommandId=command_id, InstanceId=instance)
            except ClientError as error:
                if error.response["Error"]["Code"] == "InvocationDoesNotExist":
                    continue
                raise
            status = invocation["Status"]
            if status in {"Pending", "InProgress", "Delayed"}:
                continue
            if status != "Success" or "DIRECT_STAGING_TEXTBOOK_RUNTIME_VERIFIED" not in (
                invocation.get("StandardOutputContent", "").splitlines()
            ):
                raise RuntimeError(f"A direct staging textbook read failed ({status})")
            pending.remove((command_id, instance))
        if pending:
            time.sleep(3)
    if pending:
        raise RuntimeError("Timed out verifying the staging ECS role's direct textbook access")
    print("STAGING_RUNTIME_TEXTBOOK_READS_VERIFIED replicas=2 samples_per_replica=2", flush=True)
