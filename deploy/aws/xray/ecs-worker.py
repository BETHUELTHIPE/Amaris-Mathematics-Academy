"""Roll out the backwards-compatible tracing image to the singleton ECS task."""

import os
from pathlib import Path
import re
import runpy
import subprocess
import sys
import time

release_tools = Path(__file__).resolve().parent
release = runpy.run_path(str(release_tools / "ecs-release.py"))
ecs, session = release["ecs"], release["session"]
cluster, jobs = release["CLUSTER"], release["JOBS"]


def ready(expected):
    deadline = time.monotonic() + 420
    while time.monotonic() < deadline:
        service, = ecs.describe_services(cluster=cluster, services=[jobs])["services"]
        if service["taskDefinition"] == expected and service["runningCount"] == 1 and not service["pendingCount"]:
            deployments = service["deployments"]
            if len(deployments) == 1 and deployments[0].get("rolloutState") == "COMPLETED":
                task_arns = ecs.list_tasks(cluster=cluster, serviceName=jobs, desiredStatus="RUNNING")["taskArns"]
                if len(task_arns) == 1:
                    task, = ecs.describe_tasks(cluster=cluster, tasks=task_arns)["tasks"]
                    healthy = {
                        row["name"] for row in task["containers"]
                        if row["lastStatus"] == "RUNNING" and row.get("healthStatus") == "HEALTHY"
                    }
                    if task["taskDefinitionArn"] == expected and healthy == {"celery-worker", "celery-beat"}:
                        print(f"PASS: one healthy worker and one healthy Beat on {expected.rsplit('/', 1)[-1]}.", flush=True)
                        return
        time.sleep(6)
    raise RuntimeError("The singleton worker and Beat did not become healthy.")


def rollout():
    assert session.client("sts").get_caller_identity()["Account"] == release["ACCOUNT"]
    release["service"](release["WEB"], release["BASE_WEB"], 2)
    current = release["service"](jobs, release["BASE_JOBS"], 1)
    config = current["deploymentConfiguration"]
    assert config.get("strategy", "ROLLING") == "ROLLING"
    assert config["minimumHealthyPercent"] == 0 and config["maximumPercent"] == 100
    prior = current["taskDefinition"]
    ready(prior)
    task = release["definition"](prior)
    assert not task.get("taskRoleArn")
    sha = os.environ["BACKEND_SHA"]
    digest = os.environ["BACKEND_DIGEST"]
    assert re.fullmatch(r"[0-9a-f]{40}", sha) and re.fullmatch(r"sha256:[0-9a-f]{64}", digest)
    image = release["REPOSITORY"] + "@" + digest
    containers = task["containerDefinitions"]
    assert {row["name"] for row in containers} == {"celery-worker", "celery-beat"}
    for row in containers:
        assert row["image"] == release["BASE_IMAGE"]
        release["tracing_container"](row, image, sha)
    task["taskRoleArn"] = release["celery_role"]()
    candidate = ecs.register_task_definition(**task, tags=[
        {"key": "Environment", "value": "staging"},
        {"key": "Purpose", "value": "xray-correlation"},
        {"key": "ReleaseGitSha", "value": sha},
    ])["taskDefinition"]["taskDefinitionArn"]
    ecs.update_service(cluster=cluster, service=jobs, taskDefinition=candidate)
    try:
        ready(candidate)
        env = {**os.environ, "JOBS_TASK": candidate, "XRAY_RELEASE_DIR": str(release_tools)}
        subprocess.run([sys.executable, str(release_tools / "ecs-verify.py"), "worker"], env=env, check=True)
    except BaseException:
        state, = ecs.describe_services(cluster=cluster, services=[jobs])["services"]
        if state["taskDefinition"] == candidate:
            ecs.update_service(cluster=cluster, service=jobs, taskDefinition=prior)
        ready(prior)
        print("Restored the healthy staging singleton after the verification failure.", flush=True)
        raise
    print("PASS: the traced Celery worker and Beat are the active staging singleton.", flush=True)


if __name__ == "__main__":
    rollout()
