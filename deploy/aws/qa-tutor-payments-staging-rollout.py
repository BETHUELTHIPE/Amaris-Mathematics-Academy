"""Release the approved payment candidate to the existing AWS staging replicas only."""
import importlib.util
import json
import os
from pathlib import Path
import re
import signal
import subprocess
from urllib.request import urlopen

source = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("rollout", "deploy/aws/private-consoles/activate-private-consoles.py")
roll = importlib.util.module_from_spec(spec)
spec.loader.exec_module(roll)
roll.BASE_WEB = "amaris-ecs-staging-alb-web:39"
roll.BASE_JOBS = "amaris-ecs-staging-singleton-jobs:15"
roll.TAG = "AmarisTutorPaymentStagingPause"
signal.signal(signal.SIGTERM, roll.terminate)
backend_sha = "89ae4dd9a0d934b04da37b6afcc26572daedb41e"
frontend_sha = "ee6c3781e6f3ff7c18f37168db07cbd2964c52fa"
repo = "amaris-staging-frontend"
uri = f"{roll.ACCOUNT}.dkr.ecr.{roll.REGION}.amazonaws.com/{repo}"
old_backend = "sha256:8a02f416195ae50d96380deb61ce96ea048b71cf08a7fc305baa32147ecdf4a6"
old_frontend = "sha256:02c1861a353ba397c3b6b102fd0316802ddb857f472ffa27437c31ba3b723d1e"
expected_backend = "sha256:1e0784e76c3414081278edb11b15a769a41f10851846ac626326eecf211640a1"


def image(component, sha):
    row, = roll.session.client("ecr").describe_images(
        repositoryName=repo, imageIds=[{"imageTag": f"tutor-payments-{component}-{sha}"}],
    )["imageDetails"]
    digest = row["imageDigest"]
    assert re.fullmatch(r"sha256:[0-9a-f]{64}", digest)
    return digest


def task_definition(arn):
    current = roll.ecs.describe_task_definition(taskDefinition=arn)["taskDefinition"]
    fields = roll.ecs.meta.service_model.operation_model("RegisterTaskDefinition").input_shape.members
    data = {key: value for key, value in current.items() if key in fields}
    data["tags"] = [
        {"key": "Environment", "value": "staging"},
        {"key": "BackendReleaseGitSha", "value": backend_sha},
        {"key": "FrontendReleaseGitSha", "value": frontend_sha},
    ]
    return data


def register(data):
    return roll.ecs.register_task_definition(**data)["taskDefinition"]["taskDefinitionArn"]


def configure(row, digest, backend=False):
    row["image"] = f"{uri}@{digest}"
    if backend:
        updates = {"RELEASE_GIT_SHA": backend_sha, "TUTOR_MANUAL_EFT_RECORDING_ENABLED": "false"}
        assert not any(x["name"] in updates for x in row.get("secrets", []))
        row["environment"] = [x for x in row.get("environment", []) if x["name"] not in updates]
        row["environment"] += [{"name": k, "value": v} for k, v in updates.items()]


def check_replica(task, mode):
    instance, = roll.ecs.describe_container_instances(
        cluster=roll.CLUSTER, containerInstances=[task["containerInstanceArn"]],
    )["containerInstances"]
    host = instance["ec2InstanceId"]
    assert host in roll.HOSTS
    images = {row["name"]: row.get("imageDigest") for row in task["containers"]}
    assert images["backend"] == backend_image
    if mode != "migrate":
        assert images["frontend"] == frontend_image
    subprocess.run(
        ["bash", "deploy/aws/ecs/run-on-host.sh", host, str(source / "qa-tutor-payments-staging-check.sh"),
         task["taskArn"].rsplit("/", 1)[-1], mode], check=True, timeout=125,
    )
    return host


def migrate_canary(revision, web):
    data = task_definition(revision)
    data["family"] = "amaris-staging-tutor-payments-canary"
    row, = [x for x in data["containerDefinitions"] if x["name"] == "backend"]
    for key in ("dependsOn", "links", "volumesFrom"):
        row.pop(key, None)
    data["containerDefinitions"] = [row]
    canary = register(data)
    arns = []
    tag = f"payout-preflight-{roll.RUN}"
    try:
        launched = roll.ecs.run_task(
            cluster=roll.CLUSTER, taskDefinition=canary, launchType="EC2", count=1,
            networkConfiguration=web["networkConfiguration"], startedBy=tag, clientToken=tag,
        )
        arns = [r["taskArn"] for r in launched["tasks"]]
        assert not launched["failures"] and len(arns) == 1, "No room on an existing host for the candidate migration check."

        def ready():
            task, = roll.details(arns)
            assert task["lastStatus"] != "STOPPED", "The isolated migration task stopped."
            return task if task["lastStatus"] == "RUNNING" and task["healthStatus"] == "HEALTHY" else None

        check_replica(roll.wait(220, "The isolated migration task is not healthy.", ready), "migrate")
    finally:
        for arn in arns:
            roll.ecs.stop_task(cluster=roll.CLUSTER, task=arn, reason="Staging payout migration check completed")
        if arns:
            roll.ecs.get_waiter("tasks_stopped").wait(cluster=roll.CLUSTER, tasks=arns, WaiterConfig={"Delay": 5, "MaxAttempts": 29})
        roll.ecs.deregister_task_definition(taskDefinition=canary)


def job_health(revision, digest):
    state = roll.service(roll.JOBS)
    if not roll.steady(state, revision, 1):
        return False
    rows = roll.tasks(roll.JOBS)
    if len(rows) != 1:
        return False
    running = {r["name"] for r in rows[0]["containers"] if r["lastStatus"] == "RUNNING"
               and r["healthStatus"] == "HEALTHY" and r.get("imageDigest") == digest}
    return rows[0]["healthStatus"] == "HEALTHY" and running == {"celery-worker", "celery-beat"}


def stop_jobs(revision):
    roll.ecs.update_service(cluster=roll.CLUSTER, service=roll.JOBS, desiredCount=0)
    roll.wait(210, "The singleton jobs did not stop.", lambda: roll.steady(roll.service(roll.JOBS), revision, 0) and not roll.tasks(roll.JOBS))


def advance_jobs(revision):
    old = roll.service(roll.JOBS)
    assert job_health(roll.BASE_JOBS, old_backend) and roll.marker(old) is None
    tag = roll.TAG + "JobsRevision"
    roll.ecs.tag_resource(resourceArn=old["serviceArn"], tags=[{"key": tag, "value": roll.RUN}])
    try:
        stop_jobs(roll.BASE_JOBS)
        roll.ecs.update_service(cluster=roll.CLUSTER, service=roll.JOBS, taskDefinition=revision, desiredCount=1)
        roll.wait(400, "The candidate worker and Beat did not both become healthy.", lambda: job_health(revision, backend_image))
    except BaseException:
        current = roll.service(roll.JOBS)["taskDefinition"]
        stop_jobs(current)
        roll.ecs.update_service(cluster=roll.CLUSTER, service=roll.JOBS, taskDefinition=old["taskDefinition"], desiredCount=1)
        roll.wait(400, "Restoring the original worker and Beat requires attention.", lambda: job_health(roll.BASE_JOBS, old_backend))
        raise
    finally:
        if job_health(roll.BASE_JOBS, old_backend) or job_health(revision, backend_image):
            roll.ecs.untag_resource(resourceArn=old["serviceArn"], tagKeys=[tag])


def recover():
    roll.restore_jobs()
    tag = roll.TAG + "JobsRevision"
    info = roll.service(roll.JOBS)
    if not any(r["key"] == tag and r["value"] == roll.RUN for r in info.get("tags", [])):
        return
    if not job_health(roll.BASE_JOBS, old_backend):
        stop_jobs(info["taskDefinition"])
        roll.ecs.update_service(cluster=roll.CLUSTER, service=roll.JOBS, taskDefinition=roll.BASE_JOBS, desiredCount=1)
        roll.wait(400, "Restoring the original singleton requires attention.", lambda: job_health(roll.BASE_JOBS, old_backend))
    roll.ecs.untag_resource(resourceArn=info["serviceArn"], tagKeys=[tag])


assert roll.session.client("sts").get_caller_identity()["Account"] == roll.ACCOUNT
if os.getenv("RECOVER_TUTOR_PAYMENT_JOBS") == "1":
    recover()
    raise SystemExit(0)

web = roll.service(roll.WEB)
jobs = roll.service(roll.JOBS)
assert roll.steady(web, roll.BASE_WEB, 2)
assert job_health(roll.BASE_JOBS, old_backend)
base = roll.healthy_web_rows(web["taskDefinition"])
assert base and all(
    {"backend": old_backend, "frontend": old_frontend}.items()
    <= {r["name"]: r.get("imageDigest") for r in t["containers"]}.items() for t in base
)
with urlopen(roll.ORIGIN + "/health/version/", timeout=15) as response:
    assert json.load(response)["git_sha"] == "6005d136521293c77ae1eb8e99bd822ad9e3ebee"
backend_image = image("backend", backend_sha)
frontend_image = image("frontend", frontend_sha)
assert backend_image == expected_backend
assert frontend_image == os.environ['EXPECTED_TUTOR_FRONTEND_DIGEST']
web_data = task_definition(web["taskDefinition"])
jobs_data = task_definition(jobs["taskDefinition"])
for row in web_data["containerDefinitions"]:
    if row["name"] in {"backend", "frontend"}:
        configure(row, backend_image if row["name"] == "backend" else frontend_image, row["name"] == "backend")
assert {r["name"] for r in jobs_data["containerDefinitions"]} == {"celery-worker", "celery-beat"}
for row in jobs_data["containerDefinitions"]:
    configure(row, backend_image, True)
web_rev = register(web_data)
jobs_rev = register(jobs_data)
migrate_canary(web_rev, web)
roll.verify_admin = check_replica
roll.promote(web_rev, web)
roll.wait(340, "The original singleton did not return healthy after web cutover.", lambda: job_health(roll.BASE_JOBS, old_backend))
advance_jobs(jobs_rev)
with urlopen(roll.ORIGIN + "/health/version/", timeout=15) as response:
    assert json.load(response)["git_sha"] == backend_sha
with urlopen(roll.ORIGIN + "/health/dependencies/", timeout=15) as response:
    assert json.load(response)["status"] == "ok"
print(f"PASS: both staging web replicas and the singleton worker/Beat use the verified pair: {backend_image}, {frontend_image}.")
