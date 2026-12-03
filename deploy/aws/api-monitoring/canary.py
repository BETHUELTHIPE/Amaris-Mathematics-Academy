"""Check CloudWatch API telemetry on one isolated staging task, with no service update."""
import json
import os
from pathlib import Path
import subprocess
import time
import signal

import boto3

from monitor import configure

REGION = "eu-north-1"
ACCOUNT = "110156539003"
CLUSTER = "amaris-ecs-staging"
SERVICE = "amaris-web-staging-stateless"
GROUP = "/amaris/mathematics-academy/staging"
FAMILY = "amaris-staging-api-cloudwatch-canary"
MARKER = "amaris-cloudwatch-canary-private-marker"
PROBE = r"""#!/usr/bin/env bash
set -euo pipefail
[[ "$1" =~ ^[a-f0-9]{32}$ ]]
task="arn:aws:ecs:eu-north-1:110156539003:task/amaris-ecs-staging/$1"
backend="$(docker ps -q --filter "label=com.amazonaws.ecs.task-arn=$task" --filter label=com.amazonaws.ecs.container-name=backend)"
[[ "$backend" =~ ^[a-f0-9]{12,64}$ ]]
docker exec -i "$backend" python - <<'PYTHON'
from urllib.request import Request, urlopen
for path in ("/api/auth-state", "/api/v1/courses/"):
    request = Request("http://127.0.0.1:8080" + path + "?probe=amaris-cloudwatch-canary-private-marker",
                      headers={"Host": "16.171.164.5", "X-Forwarded-Proto": "https", "Connection": "close"})
    with urlopen(request, timeout=12) as response:
        assert response.status == 200 and response.headers.get_content_type() == "application/json"
print("PASS: the frontend and Django returned JSON through the staging canary gateway.")
PYTHON
"""


def main():
    session = boto3.Session(region_name=REGION)
    assert session.client("sts").get_caller_identity()["Account"] == ACCOUNT
    ecs, logs = session.client("ecs"), session.client("logs")
    web, = ecs.describe_services(cluster=CLUSTER, services=[SERVICE])["services"]
    assert web["status"] == "ACTIVE" and web["runningCount"] == web["desiredCount"] == 2
    assert len(web["deployments"]) == 1 and web["pendingCount"] == 0
    definition = ecs.describe_task_definition(taskDefinition=web["taskDefinition"])["taskDefinition"]
    assert definition["networkMode"] == "awsvpc"
    assert definition["runtimePlatform"]["cpuArchitecture"] == "ARM64"
    fields = ecs.meta.service_model.operation_model("RegisterTaskDefinition").input_shape.members
    candidate = configure({k: v for k, v in definition.items() if k in fields}, GROUP, REGION)
    candidate["family"] = FAMILY
    revision = ecs.register_task_definition(**candidate)["taskDefinition"]["taskDefinitionArn"]
    run_id = f"api-cw-{os.environ['GITHUB_RUN_ID']}-{os.environ['GITHUB_RUN_ATTEMPT']}"
    task = None
    try:
        launch = ecs.run_task(
            cluster=CLUSTER, taskDefinition=revision, launchType="EC2", count=1,
            networkConfiguration=web["networkConfiguration"], startedBy=run_id, clientToken=run_id,
        )
        if launch["tasks"]:
            task = launch["tasks"][0]["taskArn"]
        if not task or launch["failures"]:
            raise RuntimeError("There is no available placement for an isolated staging task.")
        state = None
        for _ in range(32):
            state, = ecs.describe_tasks(cluster=CLUSTER, tasks=[task])["tasks"]
            if state["lastStatus"] == "STOPPED":
                raise RuntimeError("The canary stopped during startup: " + state.get("stopCode", "unknown"))
            if state["lastStatus"] == "RUNNING" and state.get("healthStatus") == "HEALTHY":
                break
            time.sleep(7)
        else:
            raise RuntimeError("The API telemetry canary did not become healthy.")
        host, = ecs.describe_container_instances(
            cluster=CLUSTER, containerInstances=[state["containerInstanceArn"]],
        )["containerInstances"]
        script = Path(os.environ["RUNNER_TEMP"]) / "amaris-api-canary-probe.sh"
        script.write_text(PROBE, encoding="utf-8")
        task_id = task.rsplit("/", 1)[-1]
        subprocess.run(
            ["bash", "deploy/aws/ecs/run-on-host.sh", host["ec2InstanceId"], str(script), task_id],
            check=True, timeout=120,
        )
        for _ in range(25):
            events = logs.filter_log_events(
                logGroupName=GROUP, logStreamNamePrefix=f"api/cms/{task_id}",
                filterPattern='{ $.event = "amaris_api_request" }',
            )["events"]
            results = set()
            for row in events:
                assert MARKER not in row["message"], "The gateway logged a query value."
                entry = json.loads(row["message"])
                assert set(entry) == {"event", "component", "routeGroup", "method", "status", "statusClass", "durationSeconds"}
                if entry["status"] == "200":
                    results.add((entry["component"], entry["routeGroup"]))
            if {("frontend", "auth-state"), ("backend", "courses")} <= results:
                print("PASS: CloudWatch Logs received sanitized frontend and Django events from the ECS gateway.")
                break
            time.sleep(5)
        else:
            raise RuntimeError("CloudWatch did not return request events for both components.")
    finally:
        if task:
            ecs.stop_task(cluster=CLUSTER, task=task, reason="Isolated API CloudWatch verification complete")
            ecs.get_waiter("tasks_stopped").wait(
                cluster=CLUSTER, tasks=[task], WaiterConfig={"Delay": 5, "MaxAttempts": 30},
            )
        ecs.deregister_task_definition(taskDefinition=revision)


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, lambda *_: (_ for _ in ()).throw(SystemExit(143)))
    main()
