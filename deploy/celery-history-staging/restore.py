"""Recover a missing staging rollback image from the healthy ECS container's local image."""

import base64
import json
import os
import re
import subprocess
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

import boto3

from build import ACCOUNT, CLUSTER, REGION, STAGING

REPO = "amaris-staging-frontend"
REGISTRY = f"{ACCOUNT}.dkr.ecr.{REGION}.amazonaws.com"
PORTS = {"jobs": 18471, "school": 18472}
DIGEST = r"sha256:[a-f0-9]{64}"


def require(condition, text):
    if not condition:
        raise RuntimeError(text)


def recover(part):
    service_name, old_revision, name, original_digest = STAGING[part]
    session = boto3.Session(region_name=REGION)
    require(session.client("sts").get_caller_identity()["Account"] == ACCOUNT, "Unexpected AWS account")
    ecs, ecr, ssm = (session.client(item) for item in ("ecs", "ecr", "ssm"))
    service, = ecs.describe_services(cluster=CLUSTER, services=[service_name])["services"]
    require(service["taskDefinition"].endswith("/" + old_revision) and service["runningCount"] == 1
            and service["pendingCount"] == 0 and len(service["deployments"]) == 1, "Unexpected live staging revision")
    task_ids = ecs.list_tasks(cluster=CLUSTER, serviceName=service_name, desiredStatus="RUNNING")["taskArns"]
    task, = ecs.describe_tasks(cluster=CLUSTER, tasks=task_ids)["tasks"]
    require(task["lastStatus"] == "RUNNING" and task["taskDefinitionArn"] == service["taskDefinition"],
            "Expected live staging worker is not available")
    container, = [c for c in task["containers"] if c["name"] == name]
    runtime = container["runtimeId"]
    require(container["imageDigest"] == original_digest and re.fullmatch(r"[a-f0-9]{64}", runtime),
            "Running worker image does not match the pinned release")
    host, = ecs.describe_container_instances(
        cluster=CLUSTER, containerInstances=[task["containerInstanceArn"]],
    )["containerInstances"]

    # The AWS session is the only network path to this short-lived loopback socket.
    # A random path also limits access from other localhost processes during the transfer.
    import secrets
    key = secrets.token_urlsafe(32)
    port = PORTS[part]
    source = Path(__file__).with_name("restore_host.py").read_bytes()
    packed = base64.b64encode(source).decode("ascii")
    restore_command = f"printf '%s' {packed} | base64 -d | python3 - {runtime} {port} {key}"
    instance = host["ec2InstanceId"]
    command_id = ssm.send_command(
        InstanceIds=[instance], DocumentName="AWS-RunShellScript", TimeoutSeconds=570,
        Comment="Recover the local immutable image of one Stockholm staging worker",
        Parameters={"commands": [restore_command], "executionTimeout": ["540"]},
    )["Command"]["CommandId"]
    command = [
        "aws", "ssm", "start-session", "--region", REGION, "--target", instance,
        "--document-name", "AWS-StartPortForwardingSession",
        "--parameters", json.dumps({"portNumber": [str(port)], "localPortNumber": [str(port)]}),
    ]
    with subprocess.Popen(command, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) as tunnel:
        try:
            receive(part, port, key, tunnel, ecr)
        finally:
            tunnel.terminate()
            try:
                tunnel.wait(timeout=4)
            except subprocess.TimeoutExpired:
                tunnel.kill()
            ssm.cancel_command(CommandId=command_id, InstanceIds=[instance])


def receive(part, port, key, tunnel, ecr):
    url = f"http://127.0.0.1:{port}/{key}"
    started = False
    deadline = time.monotonic() + 50
    while time.monotonic() < deadline:
        require(tunnel.poll() is None, "The private Systems Manager session exited")
        try:
            with urllib.request.urlopen(url + "/ready", timeout=2) as response:
                image_id = response.read(100).decode("ascii")
            require(re.fullmatch(DIGEST, image_id), "Staging image config digest missing")
            started = True
            break
        except (urllib.error.URLError, OSError):
            time.sleep(1)
    require(started, "The private image recovery socket did not become ready")
    with tempfile.TemporaryDirectory() as tmp:
        archive = Path(tmp) / "rollback.tar.gz"
        with urllib.request.urlopen(url + "/image", timeout=90) as response, archive.open("wb") as out:
            copy_archive(response, out)
        subprocess.run(["docker", "load", "--input", str(archive)], stdout=subprocess.DEVNULL, check=True)
    loaded = subprocess.check_output(
        ["docker", "image", "inspect", "--format", "{{.Id}} {{.Architecture}}", image_id], text=True,
    ).strip()
    require(loaded == image_id + " arm64", "Restored image does not match the running ARM64 container")
    tag = f"celery-history-rollback-{part}-{os.environ['GITHUB_RUN_ID']}-{os.environ['GITHUB_RUN_ATTEMPT']}"
    image = f"{REGISTRY}/{REPO}:{tag}"
    subprocess.run(["docker", "tag", image_id, image], check=True)
    subprocess.run(["docker", "push", image], check=True)
    result, = ecr.batch_get_image(repositoryName=REPO, imageIds=[{"imageTag": tag}])["images"]
    require(json.loads(result["imageManifest"])["config"]["digest"] == image_id, "Rollback image configuration did not survive")
    print("RESTORED_STAGING_CELERY_ROLLBACK", part, result["imageId"]["imageDigest"], image_id, flush=True)


def copy_archive(response, out):
    import shutil
    shutil.copyfileobj(response, out, length=1024 * 1024)


if __name__ == "__main__":
    recover(os.environ["CELERY_RELEASE_PART"])
