"""Run one isolated web candidate on an existing staging host without routing traffic."""

import json
import os
from pathlib import Path
import re
import runpy
import signal
import subprocess
import time
from urllib.request import urlopen


HERE = Path(__file__).resolve().parent
release = runpy.run_path(str(HERE / "ecs-release.py"))
verify = runpy.run_path(str(HERE / "ecs-verify.py"))
ecs = release["ecs"]
session = release["session"]
cluster = release["CLUSTER"]
permanent_hosts = release["HOSTS"]
probe_family = "amaris-ecs-staging-xray-isolated-web"
started_by = f"xray-canary-{os.environ['GITHUB_RUN_ID']}-{os.environ['GITHUB_RUN_ATTEMPT']}"
private_request = r"""#!/usr/bin/env bash
set -euo pipefail
[[ "$1" =~ ^[a-f0-9]{32}$ ]]
backend="$(docker ps -q --filter "label=com.amazonaws.ecs.task-arn=arn:aws:ecs:eu-north-1:110156539003:task/amaris-ecs-staging/$1" --filter label=com.amazonaws.ecs.container-name=backend)"
[[ "$backend" =~ ^[a-f0-9]{12,64}$ ]]
docker exec -i "$backend" python - <<'PY'
from urllib.request import Request, urlopen

request = Request(
    "http://127.0.0.1:8000/api/v1/courses/",
    headers={"Host": "16.171.164.5", "X-Forwarded-Proto": "https", "Connection": "close"},
)
for _ in range(96):
    with urlopen(request, timeout=3) as response:
        assert response.status == 200
        assert response.headers.get_content_type() == "application/json"
print("PASS: all isolated requests reached the Django API.")
PY
"""


def web_baseline():
    web = release["service"](release["WEB"], release["BASE_WEB"], 2)
    with urlopen(verify["ORIGIN"] + "/health/version/", timeout=12) as response:
        assert json.load(response)["git_sha"] == release["BASE_SHA"]
    return web


def isolated_revision(image, sha):
    known_revision = release["BASE_WEB"].rsplit(":", 1)[0] + ":25"
    task = release["definition"](known_revision)
    assert task["taskRoleArn"] == f"arn:aws:iam::{release['ACCOUNT']}:role/{release['WEB_ROLE']}"
    backend, = (container for container in task["containerDefinitions"] if container["name"] == "backend")
    assert {"name": "AMARIS_OTEL_DESTINATION", "value": "xray"} in backend["environment"]
    release["tracing_container"](backend, image, sha)
    task["family"] = probe_family
    return ecs.register_task_definition(**task, tags=[
        {"key": "Environment", "value": "staging"},
        {"key": "Purpose", "value": "isolated-asgi-xray-verification"},
        {"key": "ReleaseGitSha", "value": sha},
    ])["taskDefinition"]["taskDefinitionArn"]


def healthy(arn):
    deadline = time.monotonic() + 420
    while time.monotonic() < deadline:
        task, = ecs.describe_tasks(cluster=cluster, tasks=[arn])["tasks"]
        if task["lastStatus"] == "STOPPED":
            raise RuntimeError(f"Isolated task stopped during startup. ECS stop code {task.get('stopCode')}.")
        if task["lastStatus"] == "RUNNING" and task.get("healthStatus") == "HEALTHY":
            return task
        time.sleep(7)
    raise RuntimeError("The isolated ECS task did not become healthy")


def main():
    assert session.client("sts").get_caller_identity()["Account"] == release["ACCOUNT"]
    web = web_baseline()
    release["service"](release["JOBS"], "amaris-ecs-staging-singleton-jobs:11", 1)
    arns = ecs.list_container_instances(cluster=cluster, status="ACTIVE")["containerInstanceArns"]
    assert len(arns) == 2
    rows = ecs.describe_container_instances(cluster=cluster, containerInstances=arns)["containerInstances"]
    assert {row["ec2InstanceId"] for row in rows if row["agentConnected"]} == permanent_hosts
    host_by_arn = {row["containerInstanceArn"]: row["ec2InstanceId"] for row in rows}
    sha = os.environ["BACKEND_SHA"]
    assert re.fullmatch(r"[0-9a-f]{40}", sha)
    digest = session.client("ecr").describe_images(
        repositoryName="amaris-staging-frontend",
        imageIds=[{"imageTag": "xray-backend-" + sha}],
    )["imageDetails"][0]["imageDigest"]
    assert re.fullmatch(r"sha256:[0-9a-f]{64}", digest)
    revision = isolated_revision(release["REPOSITORY"] + "@" + digest, sha)
    arns = []
    try:
        response = ecs.run_task(
            cluster=cluster,
            launchType="EC2",
            taskDefinition=revision,
            networkConfiguration=web["networkConfiguration"],
            count=1,
            startedBy=started_by,
            clientToken=started_by,
            tags=[{"key": "Environment", "value": "staging"}, {"key": "Purpose", "value": "isolated-xray"}],
        )
        arns = [row["taskArn"] for row in response["tasks"]]
        assert not response["failures"] and len(arns) == 1, "No existing placement slot was available"
        task_arn, = arns
        task = healthy(task_arn)
        assert task["taskDefinitionArn"] == revision and task["group"] == f"family:{probe_family}"
        host_id = host_by_arn[task["containerInstanceArn"]]
        backend, = (c for c in task["containers"] if c["name"] == "backend")
        assert backend["imageDigest"] == digest
        print("PASS: fixed Django image is healthy on an original staging host.", flush=True)
        web_baseline()
        script = Path(os.environ["RUNNER_TEMP"]) / "xray-private-web-canary.sh"
        script.write_text(private_request)
        start = time.time()
        subprocess.run(
            ["bash", "deploy/aws/ecs/run-on-host.sh", host_id, str(script), task_arn.rsplit("/", 1)[-1]],
            check=True,
        )
        verify["wait_for_web"](start)
    finally:
        found = ecs.list_tasks(cluster=cluster, startedBy=started_by)["taskArns"]
        tasks = list(set(arns + found))
        for task in tasks:
            ecs.stop_task(cluster=cluster, task=task, reason="Isolated Django X-Ray verification complete")
        if tasks:
            ecs.get_waiter("tasks_stopped").wait(
                cluster=cluster, tasks=tasks, WaiterConfig={"Delay": 5, "MaxAttempts": 35}
            )
        ecs.deregister_task_definition(taskDefinition=revision)
        web_baseline()
        print("PASS: isolated task removed and the original website remains healthy.", flush=True)


def terminate(signum, _frame):
    raise SystemExit(128 + signum)


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, terminate)
    main()
