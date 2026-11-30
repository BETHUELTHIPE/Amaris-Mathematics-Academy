"""Deploy the verified staging web image using the existing two ECS hosts."""

import json
import os
from pathlib import Path
import re
import runpy
import signal
import subprocess
import sys
import time
from urllib.request import urlopen

HERE = Path(__file__).resolve().parent
release = runpy.run_path(str(HERE / "ecs-release.py"))
session = release["session"]
ecs = release["ecs"]
cluster = release["CLUSTER"]
web_name = release["WEB"]
jobs_name = release["JOBS"]
permanent_hosts = release["HOSTS"]
origin = "https://16.171.164.5"
job_family = "amaris-ecs-staging-singleton-jobs:11"
job_sha = "9b9c77e871897c598e8dcd9ef4de3c44c2561c48"
job_image = release["REPOSITORY"] + "@sha256:34599d56326eb9d49b5b10f50a3df879887a227671fa1eff474e4e042b322299"
tag_key = "AmarisXRayCeleryPauseRun"
run_marker = f"{os.environ['GITHUB_RUN_ID']}-{os.environ['GITHUB_RUN_ATTEMPT']}"


def current(name):
    state, = ecs.describe_services(cluster=cluster, services=[name], include=["TAGS"])["services"]
    assert state["status"] == "ACTIVE"
    return state


def marker(service):
    return next((row["value"] for row in service.get("tags", []) if row["key"] == tag_key), None)


def tasks(name):
    arns = ecs.list_tasks(cluster=cluster, serviceName=name, desiredStatus="RUNNING")["taskArns"]
    return ecs.describe_tasks(cluster=cluster, tasks=arns)["tasks"] if arns else []


def web_ready(expected_sha):
    with urlopen(origin + "/health/version/", timeout=12) as response:
        assert json.load(response)["git_sha"] == expected_sha
    with urlopen(origin + "/health/dependencies/", timeout=12) as response:
        result = json.load(response)["dependencies"]
        assert result["postgresql"] and result["redis"]


def requirements(task_definition):
    containers = task_definition["containerDefinitions"]
    return {
        "CPU": max(int(task_definition.get("cpu") or 0), sum(c.get("cpu", 0) for c in containers)),
        "MEMORY": max(
            int(task_definition.get("memory") or 0),
            sum(c.get("memoryReservation") or c.get("memory", 0) for c in containers),
        ),
    }


def check_capacity(web_rows, job_rows, web_requirements, job_requirements):
    arns = ecs.list_container_instances(cluster=cluster, status="ACTIVE")["containerInstanceArns"]
    assert len(arns) == 2
    hosts = ecs.describe_container_instances(cluster=cluster, containerInstances=arns)["containerInstances"]
    assert {h["ec2InstanceId"] for h in hosts if h["agentConnected"]} == permanent_hosts
    assert len(web_rows) == 2 and {task["containerInstanceArn"] for task in web_rows} == set(arns)
    assert all(task["lastStatus"] == "RUNNING" and task["healthStatus"] == "HEALTHY" for task in web_rows)
    jobs_host = job_rows[0]["containerInstanceArn"] if job_rows else None

    ec2 = session.client("ec2")
    capacity, = ec2.describe_instance_types(InstanceTypes=["t4g.small"])["InstanceTypes"]
    eni_limit = capacity["NetworkInfo"]["MaximumNetworkInterfaces"]
    instances = {
        node["InstanceId"]: node
        for group in ec2.describe_instances(InstanceIds=sorted(permanent_hosts))["Reservations"]
        for node in group["Instances"]
    }
    for host in hosts:
        instance = instances[host["ec2InstanceId"]]
        assert instance["InstanceType"] == "t4g.small" and instance["State"]["Name"] == "running"
        available = {r["name"]: r.get("integerValue", 0) for r in host["remainingResources"]}
        reclaimed = host["containerInstanceArn"] == jobs_host
        eni_slots = eni_limit - len(instance["NetworkInterfaces"]) + int(reclaimed)
        assert eni_slots >= 1, "A staging host lacks a free network interface for the replacement task"
        assert all(
            available.get(key, 0) + (job_requirements[key] if reclaimed else 0) >= need
            for key, need in web_requirements.items()
        ), "A staging host lacks ECS memory or CPU for the rollout"
    print("PASS: one blue-green placement slot on each original host is available after the pause.", flush=True)


def jobs_healthy():
    deadline = time.monotonic() + 480
    while time.monotonic() < deadline:
        service = current(jobs_name)
        if service["desiredCount"] == service["runningCount"] == 1 and not service["pendingCount"]:
            active = tasks(jobs_name)
            if len(active) == 1 and active[0]["taskDefinitionArn"].endswith("/" + job_family):
                names = {
                    row["name"] for row in active[0]["containers"]
                    if row["lastStatus"] == "RUNNING" and row.get("healthStatus") == "HEALTHY"
                    and row.get("imageDigest") == job_image.split("@", 1)[1]
                }
                if names == {"celery-worker", "celery-beat"}:
                    print("PASS: one staging Celery worker and one Beat scheduler are healthy.", flush=True)
                    return active[0]
        time.sleep(7)
    raise RuntimeError("The existing staging singleton did not resume health")


def restore_jobs():
    service = current(jobs_name)
    assert service["taskDefinition"].endswith("/" + job_family)
    current_marker = marker(service)
    if current_marker is None:
        assert service["desiredCount"] == 1, "Staging Celery has no pause marker for this rollout"
        jobs_healthy()
        return
    assert current_marker == run_marker, "Staging Celery belongs to another rollout"
    assert service["desiredCount"] in {0, 1}
    if service["desiredCount"] == 0:
        ecs.update_service(cluster=cluster, service=jobs_name, desiredCount=1)
        print("Requested immediate restart of the existing Celery singleton.", flush=True)
    jobs_healthy()
    ecs.untag_resource(resourceArn=service["serviceArn"], tagKeys=[tag_key])


def wait_for_pause():
    deadline = time.monotonic() + 200
    while time.monotonic() < deadline:
        state = current(jobs_name)
        if state["desiredCount"] == state["runningCount"] == state["pendingCount"] == 0 and not tasks(jobs_name):
            return
        time.sleep(5)
    raise RuntimeError("The existing Celery task did not finish its shutdown")


def register_web(sha, digest):
    previous_candidate = release["BASE_WEB"].rsplit(":", 1)[0] + ":25"
    task = release["definition"](previous_candidate)
    assert task["taskRoleArn"] == f"arn:aws:iam::{release['ACCOUNT']}:role/{release['WEB_ROLE']}"
    backend, = (c for c in task["containerDefinitions"] if c["name"] == "backend")
    frontend, = (c for c in task["containerDefinitions"] if c["name"] == "frontend")
    assert frontend["image"] == release["FRONTEND"]
    assert {"name": "AMARIS_OTEL_DESTINATION", "value": "xray"} in backend["environment"]
    release["tracing_container"](backend, release["REPOSITORY"] + "@" + digest, sha)
    return ecs.register_task_definition(**task, tags=[
        {"key": "Environment", "value": "staging"},
        {"key": "Purpose", "value": "asgi-http-xray"},
        {"key": "ReleaseGitSha", "value": sha},
    ])["taskDefinition"]["taskDefinitionArn"]


def run_native(env):
    command = [sys.executable, "deploy/aws/paystack/staging-native-rollout.py", "existing"]
    child = subprocess.Popen(command, env=env)
    try:
        if child.wait(timeout=960) != 0:
            raise RuntimeError("The native ECS rollout failed. Check the rollback evidence above.")
    finally:
        if child.poll() is None:
            child.terminate()
            child.wait(timeout=650)


def deploy():
    sha = os.environ["BACKEND_SHA"]
    assert re.fullmatch(r"[a-f0-9]{40}", sha)
    web = release["service"](web_name, release["BASE_WEB"], 2)
    assert web["deploymentConfiguration"]["strategy"] == "BLUE_GREEN"
    assert web["deploymentConfiguration"]["alarms"]["rollback"]
    assert web["placementConstraints"] == [{"type": "distinctInstance"}]
    web_ready(release["BASE_SHA"])
    jobs = release["service"](jobs_name, job_family, 1)
    assert marker(current(jobs_name)) is None
    active_job = jobs_healthy()
    live_web = tasks(web_name)
    original_web_arns = {task["taskArn"] for task in live_web}
    web_resources = requirements(release["definition"](web["taskDefinition"]))
    job_resources = requirements(release["definition"](jobs["taskDefinition"]))
    check_capacity(live_web, [active_job], web_resources, job_resources)

    digest = session.client("ecr").describe_images(
        repositoryName="amaris-staging-frontend",
        imageIds=[{"imageTag": f"xray-backend-{sha}"}],
    )["imageDetails"][0]["imageDigest"]
    assert digest == "sha256:4e4d9c4b3e428669be36a6ccc6c853e8d551d3de139d7d1dd8f96b0a7ecd4309"
    candidate = register_web(sha, digest)
    env = {**os.environ, "CANDIDATE_TASK": candidate, "BACKEND_DIGEST": digest}
    with open(os.environ["GITHUB_ENV"], "a", encoding="utf-8") as output:
        output.write(f"CANDIDATE_TASK={candidate}\nJOBS_TASK={jobs['taskDefinition']}\n")
    subprocess.run(
        [sys.executable, "deploy/aws/paystack/staging-native-rollout.py", "check"], env=env, check=True
    )

    ecs.tag_resource(resourceArn=jobs["serviceArn"], tags=[{"key": tag_key, "value": run_marker}])
    pause_started = time.monotonic()
    try:
        ecs.update_service(cluster=cluster, service=jobs_name, desiredCount=0)
        print("Paused the staging Celery singleton to release one task network interface.", flush=True)
        wait_for_pause()
        deadline = time.monotonic() + 75
        while True:
            try:
                rows = tasks(web_name)
                assert {task["taskArn"] for task in rows} == original_web_arns
                check_capacity(rows, [], web_resources, job_resources)
                break
            except AssertionError:
                if time.monotonic() >= deadline:
                    raise
                time.sleep(5)
        web_ready(release["BASE_SHA"])
        run_native(env)
        subprocess.run(
            [sys.executable, "deploy/aws/paystack/staging-native-rollout.py", "check-final"], env=env, check=True
        )
    finally:
        restore_jobs()
        print(f"Staging Celery pause and health recovery took {round(time.monotonic() - pause_started)} seconds.", flush=True)

    web_ready(sha)
    print("PASS: the corrected website is live on the two original staging hosts.", flush=True)


def terminate(signum, _frame):
    raise SystemExit(128 + signum)


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, terminate)
    assert session.client("sts").get_caller_identity()["Account"] == release["ACCOUNT"]
    {"deploy": deploy, "restore": restore_jobs}[sys.argv[1]]()
