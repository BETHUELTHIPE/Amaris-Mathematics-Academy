"""Run Airflow on staging as this repository describes it.

python deploy/aws/staging_airflow.py check   show what differs; changes nothing
python deploy/aws/staging_airflow.py apply   build and start it, then wait for one round of checks to pass

One ECS task holds everything: Airflow, the relay the website's admin opens it through, and the feeder
that writes anonymous student and tutor counts every quarter hour. Before this, Airflow ran in two tasks,
nothing fed it, and the relay could trust a certificate from an earlier start. If the new task does not
work, both old tasks are put back and the checks are paused again.
"""

import argparse
import base64
import hashlib
import importlib.util
import json
import re
import subprocess
import sys
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

from staging_monitoring import CLUSTER, HOST_NAME, REGION, Refused, check, differs, shell

SERVICE = "amaris-staging-airflow-private-relay"
REPLACED = "amaris-staging-airflow-private"
WEBSITE = "amaris-web-staging-stateless"
REPOSITORY = "amaris-staging-frontend"
SOURCE = Path(__file__).resolve().parents[2] / "backend/ops/shared_airflow"
FILES = (
    "staging.Dockerfile",
    "run.py",
    "ecs_task.py",
    "workflow_catalog.py",
    "ecs-dags/amaris_workflow_audits.py",
)
# Airflow 3.3.2, as it ran on staging before.
BASE = "sha256:32b24f5daddc5dddcf8fa4ed2f36618aa5cdea759dda5b9e8ee9f4b35ef547e2"
SNAPSHOTS = "/opt/amaris-staging/airflow-core-relay-v1/snapshots"
DATABASE = "/amaris/staging/app-postgres/rds/runtime"
SETTINGS = "/amaris/aws-staging/backend"
CHECKS = "^amaris_(student|tutor)_.*_watch$"
FEEDER = """rds_url="$AMARIS_RDS_RUNTIME_URL"
unset AMARIS_RDS_RUNTIME_URL
export DATABASE_URL="${rds_url%/*}/amaris_web_staging"
unset rds_url
export DJANGO_SECRET_KEY="$(python -c 'import secrets; print(secrets.token_hex(32))')"
exec python manage.py export_workflow_snapshot --directory /run/amaris-workflow-snapshots --watch"""


def image_tag(folder=SOURCE):
    """The same files on the same Airflow always give the same name, so nothing is built twice."""
    digest = hashlib.sha256(BASE.encode())
    for name in FILES:
        digest.update(name.encode() + b"\0" + (folder / name).read_bytes())
    return "inuse-airflow-" + digest.hexdigest()[:12]


def new_definition(spec, fields, registry, airflow, backend, presence, database):
    """The running relay task, with the scheduler and the feeder beside it."""
    new = json.loads(json.dumps({k: v for k, v in spec.items() if k in fields}))
    boxes = {box["name"]: box for box in new["containerDefinitions"]}
    check({"airflow", "relay"} <= set(boxes) <= {"airflow", "relay", "feeder"}, "Unexpected Airflow containers")
    new["volumes"] = [v for v in new["volumes"] if v["name"] == "relay"]
    check(len(new["volumes"]) == 1, "The relay's shared folder is missing")
    new["volumes"].append({"name": "snapshots", "host": {"sourcePath": SNAPSHOTS}})
    shared = {"sourceVolume": "snapshots", "containerPath": "/run/amaris-workflow-snapshots"}

    main = boxes["airflow"]
    for name in ("entryPoint", "command"):
        main.pop(name, None)  # The image starts Airflow by itself.
    main.update(
        image=f"{registry}/{REPOSITORY}@{airflow}",
        cpu=512,
        memory=3072,
        memoryReservation=1536,
        environment=[{"name": "AMARIS_AIRFLOW_RUN_CHECKS", "value": "true"}],
        mountPoints=[
            {"sourceVolume": "relay", "containerPath": "/run/amaris-airflow-relay", "readOnly": False},
            {**shared, "readOnly": True},
        ],
        startTimeout=300,
        stopTimeout=40,
        healthCheck={
            "command": ["CMD", "python", "/app/ops/shared_airflow/ecs_task.py", "health"],
            "interval": 20,
            "timeout": 6,
            "retries": 4,
            "startPeriod": 120,
        },
    )
    # The relay reads Airflow's certificate once, when it starts. Airflow must have written it by then.
    boxes["relay"]["dependsOn"] = [{"containerName": "airflow", "condition": "HEALTHY"}]
    feeder = {
        "name": "feeder",
        "image": f"{registry}/{REPOSITORY}@{backend}",
        "cpu": 64,
        "memory": 420,
        "memoryReservation": 192,
        "essential": True,
        "entryPoint": ["/bin/sh", "-ec", FEEDER],
        "command": [],
        "portMappings": [],
        "volumesFrom": [],
        "systemControls": [],
        "environment": [
            {"name": "DATABASE_SCHEMA", "value": "public"},
            {"name": "DATABASE_SSL_REQUIRED", "value": "true"},
            {"name": "SUPABASE_DATABASE_REQUIRED", "value": "false"},
            {"name": "ZOOM_TUTOR_PRESENCE_ENABLED", "value": presence},
        ],
        "secrets": [{"name": "AMARIS_RDS_RUNTIME_URL", "valueFrom": database}],
        "mountPoints": [{**shared, "readOnly": False}],
        "logConfiguration": boxes["relay"]["logConfiguration"],
        "healthCheck": {
            "command": ["CMD-SHELL", "find /run/amaris-workflow-snapshots/alive -mmin -3 | grep -q ."],
            "interval": 30,
            "timeout": 5,
            "retries": 3,
            "startPeriod": 90,
        },
    }
    new["containerDefinitions"] = [main, boxes["relay"], feeder]
    return new


def presence_setting(settings):
    """Whether staging records tutors joining Zoom, read from the website's own settings."""
    return "true" if re.search(r"^ZOOM_TUTOR_PRESENCE_ENABLED=[\"']?true", settings, re.M | re.I) else "false"


def finished_round(output, expected, since):
    """Did every expected check pass in one and the same quarter hour, which began after `since`?

    A round from before the start proves nothing: its steps are skipped when no counts were taken.
    """
    first = since + timedelta(minutes=3)  # Checks run three minutes into their quarter hour.
    rounds: dict[str, set[str]] = {}
    for name, moment, state in re.findall(
        r'"dag_id":"([^"]+)","logical_date"\s+"run_after":"([^"]+)"\s+"state":"([^"]+)"', output
    ):
        if name in expected and state == "success" and datetime.fromisoformat(moment) >= first:
            rounds.setdefault(moment, set()).add(name)
    return any(names == expected for names in rounds.values())


def check_names():
    """Every student and tutor check this repository defines."""
    spec = importlib.util.spec_from_file_location("workflow_catalog", SOURCE / "workflow_catalog.py")
    catalog = importlib.util.module_from_spec(spec)
    sys.modules["workflow_catalog"] = catalog
    spec.loader.exec_module(catalog)
    return {f"amaris_{role}_{key.replace('-', '_')}_watch" for role, keys in catalog.CATALOG.items() for key in keys}


def build(tag, registry, ecr):
    """Build the image on this ARM64 runner and store it. Returns its digest."""
    (login,) = ecr.get_authorization_token()["authorizationData"]
    user, password = base64.b64decode(login["authorizationToken"]).decode().split(":", 1)
    repository = f"{registry}/{REPOSITORY}"

    def docker(*args, **options):
        subprocess.run(["docker", *args], check=True, stdout=subprocess.DEVNULL, **options)

    docker("login", "--username", user, "--password-stdin", registry, input=password.encode())
    try:
        base = f"BASE={repository}@{BASE}"
        docker(
            "build",
            "--platform=linux/arm64",
            "-f",
            str(SOURCE / "staging.Dockerfile"),
            "--build-arg",
            base,
            "-t",
            f"{repository}:{tag}",
            str(SOURCE),
        )
        docker("push", f"{repository}:{tag}")
    finally:
        docker("logout", registry)
    return stored(tag, ecr)


def stored(tag, ecr):
    rows = ecr.batch_get_image(repositoryName=REPOSITORY, imageIds=[{"imageTag": tag}])["images"]
    return rows[0]["imageId"]["imageDigest"] if rows else None


def run(aws, apply):
    ecs, ec2, ssm, ecr, iam = (aws(name) for name in ("ecs", "ec2", "ssm", "ecr", "iam"))

    def service(name):
        return ecs.describe_services(cluster=CLUSTER, services=[name])["services"][0]

    def definition(arn):
        return ecs.describe_task_definition(taskDefinition=arn)["taskDefinition"]

    def settled(name, arn, count=1):
        row = service(name)
        return row["taskDefinition"] == arn and row["runningCount"] == count and len(row["deployments"]) == 1

    def wait(condition, limit, pause=10):
        end = time.monotonic() + limit
        while time.monotonic() < end:
            if condition():
                return True
            time.sleep(pause)
        return False

    current, replaced = service(SERVICE), service(REPLACED)
    old = current["taskDefinition"]
    spec = definition(old)
    boxes = {b["name"]: b for b in definition(service(WEBSITE)["taskDefinition"])["containerDefinitions"]}
    website, gateway = boxes["backend"], boxes["cms"]
    backend = website["image"].split("@")[1]
    registry = website["image"].split("/")[0]
    parameters = ssm.get_parameters(Names=[DATABASE, SETTINGS], WithDecryption=True)["Parameters"]
    found = {p["Name"]: p for p in parameters}
    check(set(found) == {DATABASE, SETTINGS}, "The website's database settings are missing")
    tag = image_tag()
    digest = stored(tag, ecr)
    fields = ecs.meta.service_model.operation_model("RegisterTaskDefinition").input_shape.members
    presence = presence_setting(found[SETTINGS]["Value"])

    def wanted(image):
        return new_definition(spec, fields, registry, image, backend, presence, found[DATABASE]["ARN"])

    now = {k: v for k, v in spec.items() if k in fields}
    changed = not digest or differs(now, wanted(digest))
    print("AIRFLOW", "differs from this repository" if changed else "is up to date", flush=True)
    print("OLD AIRFLOW TASK", "is running" if replaced["desiredCount"] else "is off", flush=True)
    if not apply or not (changed or replaced["desiredCount"]):
        return
    check(settled(SERVICE, old), "Airflow is not settled")

    digest = digest or build(tag, registry, ecr)
    # The feeder needs the website's database address. Only this one parameter is added.
    iam.put_role_policy(
        RoleName=spec["executionRoleArn"].split("/")[-1],
        PolicyName="AmarisStagingAirflowWorkflowFeedV1",
        PolicyDocument=json.dumps(
            {
                "Version": "2012-10-17",
                "Statement": [{"Effect": "Allow", "Action": "ssm:GetParameters", "Resource": found[DATABASE]["ARN"]}],
            }
        ),
    )

    def server(name):
        filters = [{"Name": "tag:Name", "Values": [name]}, {"Name": "instance-state-name", "Values": ["running"]}]
        rows = ec2.describe_instances(Filters=filters)["Reservations"]
        (found,) = [i["InstanceId"] for r in rows for i in r["Instances"]]
        return found

    ok, _ = shell(ssm, server(HOST_NAME), f"install -d -m 1777 {SNAPSHOTS}")
    check(ok, "The server did not make the shared folder")
    candidate = ecs.register_task_definition(**wanted(digest))["taskDefinition"]["taskDefinitionArn"]

    def container(name, box):
        """The server and container that run `box` of this service."""
        tasks = ecs.list_tasks(cluster=CLUSTER, serviceName=name, desiredStatus="RUNNING")["taskArns"]
        task = ecs.describe_tasks(cluster=CLUSTER, tasks=tasks[:1])["tasks"][0]
        host = ecs.describe_container_instances(cluster=CLUSTER, containerInstances=[task["containerInstanceArn"]])
        (runtime,) = [c["runtimeId"] for c in task["containers"] if c["name"] == box]
        return host["containerInstances"][0]["ec2InstanceId"], runtime

    def visit(path, keep=""):
        """Open an Airflow page the way the website does: through the relay, with its certificate."""
        host, runtime = container(WEBSITE, "cms")
        keys = "/tmp/amaris-airflow-gateway-private"
        name = "airflow-relay.staging.amaris.internal"
        address = re.search(r"proxy_pass https://([0-9.]+):8444/airflow/", json.dumps(gateway)).group(1)
        curl = (
            f"curl -s -m 20 --fail --cert {keys}/gateway.pem --key {keys}/gateway.key --cacert {keys}/relay-ca.pem "
            f"--resolve {name}:8444:{address} 'https://{name}:8444/airflow{path}'"
        )
        return shell(ssm, host, f"docker exec {runtime} {curl} {keep}", 40)

    recent = "/api/v2/dags/~/dagRuns?limit=60&order_by=-run_after"
    # A server command's reply is cut at 24,000 characters, so keep only these fields.
    fields_only = """| grep -oE '"dag_id":"[^"]*","logical_date"|"run_after":"[^"]*"|"state":"[^"]*"'"""

    try:
        # Two versions must not run at once: the old one would take steps and fail them.
        ecs.update_service(cluster=CLUSTER, service=REPLACED, desiredCount=0)
        check(wait(lambda: service(REPLACED)["runningCount"] == 0, 180), "The old Airflow task did not stop")
        ecs.update_service(cluster=CLUSTER, service=SERVICE, taskDefinition=candidate)
        check(wait(lambda: settled(SERVICE, candidate), 480), "The new Airflow did not start")
        started = datetime.now(UTC)
        check(wait(lambda: visit("/")[0], 240), "The admin cannot open Airflow")
        print("AIRFLOW opens through the admin's relay", flush=True)
        names = check_names()
        passed = wait(lambda: finished_round(visit(recent, fields_only)[1], names, started), 2100, 30)
        check(passed, "The checks did not all pass")
    except BaseException:
        ecs.update_service(cluster=CLUSTER, service=SERVICE, taskDefinition=old)
        ecs.update_service(cluster=CLUSTER, service=REPLACED, desiredCount=replaced["desiredCount"])
        back = wait(
            lambda: settled(SERVICE, old) and service(REPLACED)["runningCount"] == replaced["desiredCount"], 480
        )
        if replaced["desiredCount"]:
            host, runtime = container(REPLACED, "airflow")
            pause = f"cli dags pause --treat-dag-id-as-regex --yes '{CHECKS}'"
            shell(ssm, host, f"docker exec {runtime} python /app/ops/shared_airflow/ecs_task.py {pause}", 120)
        print("PUT BACK", old.rsplit("/", 1)[-1], back, flush=True)
        raise
    print("AIRFLOW updated", old.rsplit("/", 1)[-1], "to", candidate.rsplit("/", 1)[-1], flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("action", choices=("check", "apply"))
    apply = parser.parse_args().action == "apply"

    import boto3

    try:
        run(lambda name: boto3.client(name, region_name=REGION), apply)
    except Refused as error:
        print("STOPPED:", error, flush=True)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
