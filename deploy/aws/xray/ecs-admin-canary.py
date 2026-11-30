"""Verify a Django Admin candidate without changing the live ECS service or its capacity."""

import datetime
import json
import os
from pathlib import Path
import re
import runpy
import signal
import subprocess
from urllib.request import urlopen

tools_dir = Path(__file__).resolve().parent
canary = runpy.run_path(str(tools_dir / "ecs-private-canary.py"))
release = canary["release"]
ecs = canary["ecs"]
session = canary["session"]
cluster = canary["cluster"]
started_by = f"django-admin-{os.environ['GITHUB_RUN_ID']}-{os.environ['GITHUB_RUN_ATTEMPT']}"
live_sha = "250bb8e158962e81795b2e1177effa535037a6eb"


def baseline():
    web = release["service"](release["WEB"], "amaris-ecs-staging-alb-web:26", 2)
    release["service"](release["JOBS"], "amaris-ecs-staging-singleton-jobs:11", 1)
    with urlopen("https://16.171.164.5/health/version/", timeout=12) as reply:
        assert json.load(reply)["git_sha"] == live_sha
    return web


def aws_operations():
    group = "/amaris/mathematics-academy/staging"
    groups = session.client("logs").describe_log_groups(logGroupNamePrefix=group)["logGroups"]
    assert any(row["logGroupName"] == group for row in groups)
    names = ["amaris-staging-no-healthy-targets", "amaris-staging-unhealthy-targets", "amaris-staging-alb-5xx"]
    alarms = session.client("cloudwatch").describe_alarms(AlarmNames=names)["MetricAlarms"]
    assert {row["AlarmName"] for row in alarms if row["ActionsEnabled"] and row["StateValue"] == "OK"} == set(names)
    now = datetime.datetime.now(datetime.UTC)
    traces = session.client("xray").get_trace_summaries(
        StartTime=now - datetime.timedelta(hours=2),
        EndTime=now,
        FilterExpression='service("amaris-web-staging")',
    )
    assert traces["TraceSummaries"], "No recent traces from the deployed staging website"
    print("PASS: verified the actual CloudWatch log group, enabled alarms, recent X-Ray traces and ECS services.", flush=True)


def run():
    assert session.client("sts").get_caller_identity()["Account"] == release["ACCOUNT"]
    web = baseline()
    aws_operations()
    host_arns = ecs.list_container_instances(cluster=cluster, status="ACTIVE")["containerInstanceArns"]
    rows = ecs.describe_container_instances(cluster=cluster, containerInstances=host_arns)["containerInstances"]
    host_ids = {row["containerInstanceArn"]: row["ec2InstanceId"] for row in rows if row["agentConnected"]}
    assert len(rows) == 2 and set(host_ids.values()) == release["HOSTS"]
    sha = os.environ["BACKEND_SHA"]
    assert re.fullmatch(r"[a-f0-9]{40}", sha)
    digest = session.client("ecr").describe_images(
        repositoryName="amaris-staging-frontend",
        imageIds=[{"imageTag": f"admin-backend-{sha}"}],
    )["imageDetails"][0]["imageDigest"]
    assert re.fullmatch(r"sha256:[a-f0-9]{64}", digest)
    revision = canary["isolated_revision"](release["REPOSITORY"] + "@" + digest, sha)
    task_arns = []
    try:
        result = ecs.run_task(
            cluster=cluster,
            launchType="EC2",
            taskDefinition=revision,
            networkConfiguration=web["networkConfiguration"],
            count=1,
            startedBy=started_by,
            clientToken=started_by,
        )
        task_arns = [row["taskArn"] for row in result["tasks"]]
        assert len(task_arns) == 1 and not result["failures"], "No available slot on the original hosts"
        task_arn, = task_arns
        task = canary["healthy"](task_arn)
        assert task["taskDefinitionArn"] == revision
        host = host_ids[task["containerInstanceArn"]]
        backend, = (row for row in task["containers"] if row["name"] == "backend")
        assert backend["imageDigest"] == digest
        subprocess.run(
            ["bash", "deploy/aws/ecs/run-on-host.sh", host,
             str(tools_dir / "verify-django-admin-candidate.sh"), task_arn.rsplit("/", 1)[-1], sha],
            check=True,
        )
    finally:
        tracked = set(task_arns + ecs.list_tasks(cluster=cluster, startedBy=started_by)["taskArns"])
        for task in tracked:
            ecs.stop_task(cluster=cluster, task=task, reason="Django Admin acceptance is complete")
        if tracked:
            ecs.get_waiter("tasks_stopped").wait(
                cluster=cluster, tasks=sorted(tracked), WaiterConfig={"Delay": 5, "MaxAttempts": 35}
            )
        ecs.deregister_task_definition(taskDefinition=revision)
        baseline()
        print("PASS: isolated candidate cleaned up and both deployed staging services remain healthy.", flush=True)


def terminate(signum, _frame):
    raise SystemExit(128 + signum)


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, terminate)
    run()
