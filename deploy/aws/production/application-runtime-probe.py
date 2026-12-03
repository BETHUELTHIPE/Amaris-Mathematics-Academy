"""Check read-only runtime startup from both production subnets."""

import os
from pathlib import Path

import boto3

REGION = "eu-north-1"
ACCOUNT = "110156539003"
CLUSTER = "amaris-ecs-production"
FAMILY = "amaris-production-application-runtime-probe"
TAGS = [{"key": "Environment", "value": "production"}, {"key": "Project", "value": "Amaris"}]

PROBE = """
import os
from pathlib import Path
import socket
import ssl
import subprocess
import sys
import tempfile

if len(os.environ.get("DJANGO_SECRET_KEY", "")) < 50:
    raise SystemExit("BLOCK: production Django key was missing.")
if subprocess.run(
    [sys.executable, "-m", "pip", "install", "--quiet", "psycopg[binary]==3.2.10"],
    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=45,
).returncode:
    raise SystemExit("BLOCK: could not install the isolated probe dependency.")

import psycopg

try:
    with tempfile.TemporaryDirectory() as folder:
        certificate = Path(folder) / "supabase-ca.crt"
        certificate.write_text(os.environ["SUPABASE_CA_PEM"], encoding="ascii")
        with psycopg.connect(
            os.environ["DATABASE_URL"], sslmode="verify-full", sslrootcert=str(certificate), connect_timeout=12,
        ) as db:
            db.execute("SET TRANSACTION READ ONLY")
            assert db.execute("SELECT current_user").fetchone() == ("amaris_production_app",)
            db.execute("SELECT 1 FROM public.content_tutorapplication LIMIT 0")
except (psycopg.Error, OSError, KeyError, AssertionError) as exc:
    raise SystemExit("BLOCK: the production database probe failed (" + type(exc).__name__ + ").") from None

try:
    host = os.environ["CACHE_HOST"]
    assert host.endswith(".cache.amazonaws.com")
    with socket.create_connection((host, 6379), timeout=12) as raw:
        with ssl.create_default_context().wrap_socket(raw, server_hostname=host) as tls:
            key = os.environ["CACHE_AUTH"].encode()
            command = b"*2\\r\\n$4\\r\\nAUTH\\r\\n$" + str(len(key)).encode() + b"\\r\\n" + key + b"\\r\\n"
            tls.sendall(command)
            with tls.makefile("rb") as replies:
                assert replies.readline() == b"+OK\\r\\n"
                tls.sendall(b"*1\\r\\n$4\\r\\nPING\\r\\n")
                assert replies.readline() == b"+PONG\\r\\n"
except (OSError, KeyError, AssertionError) as exc:
    raise SystemExit("BLOCK: the production Valkey probe failed (" + type(exc).__name__ + ").") from None

print("PASS: ECS injected the Django key, database login and Valkey password. Both connections used verified TLS.")
"""


def main():
    aws = boto3.Session(region_name=REGION)
    assert aws.client("sts").get_caller_identity()["Account"] == ACCOUNT
    cfn = aws.client("cloudformation")
    ecs = aws.client("ecs")

    def outputs(stack):
        data, = cfn.describe_stacks(StackName="amaris-production-" + stack)["Stacks"]
        assert data["StackStatus"] in ("CREATE_COMPLETE", "UPDATE_COMPLETE")
        return {row["OutputKey"]: row["OutputValue"] for row in data["Outputs"]}

    foundation, runtime, identity = map(outputs, ("foundation", "runtime", "application-identity"))
    assert foundation["ClusterName"] == CLUSTER
    certificate = Path(__file__).resolve().parents[3] / "backend/certificates/supabase-production-ca.crt"
    ssm = f"arn:aws:ssm:{REGION}:{ACCOUNT}:parameter/amaris/production"
    task = ecs.register_task_definition(
        family=FAMILY, networkMode="awsvpc", requiresCompatibilities=["FARGATE"], cpu="256", memory="512",
        runtimePlatform={"cpuArchitecture": "ARM64", "operatingSystemFamily": "LINUX"},
        executionRoleArn=identity["ApplicationExecutionRoleArn"],
        containerDefinitions=[{
            "name": "probe", "image": os.environ["PROBE_IMAGE"], "essential": True,
            "command": ["python", "-u", "-c", PROBE],
            "environment": [
                {"name": "CACHE_HOST", "value": runtime["CacheEndpoint"]},
                {"name": "SUPABASE_CA_PEM", "value": certificate.read_text(encoding="ascii")},
            ],
            "secrets": [
                {"name": "DJANGO_SECRET_KEY", "valueFrom": ssm + "/application/django-secret-key"},
                {"name": "DATABASE_URL", "valueFrom": ssm + "/database-url"},
                {"name": "CACHE_AUTH", "valueFrom": runtime["CacheCredentialsArn"] + ":password::"},
            ],
            "logConfiguration": {"logDriver": "awslogs", "options": {
                "awslogs-group": identity["ApplicationLogGroup"], "awslogs-region": REGION,
                "awslogs-stream-prefix": "runtime-check",
            }},
        }],
        tags=TAGS,
    )["taskDefinition"]["taskDefinitionArn"]
    arns = []
    try:
        for subnet in (foundation["PrivateSubnetA"], foundation["PrivateSubnetB"]):
            started = ecs.run_task(
                cluster=CLUSTER, taskDefinition=task, launchType="FARGATE", platformVersion="1.4.0",
                count=1, networkConfiguration={"awsvpcConfiguration": {
                    "subnets": [subnet], "securityGroups": [runtime["ApplicationSecurityGroup"]],
                    "assignPublicIp": "DISABLED",
                }}, tags=TAGS,
            )
            assert not started["failures"] and len(started["tasks"]) == 1
            arns.append(started["tasks"][0]["taskArn"])
        ecs.get_waiter("tasks_stopped").wait(
            cluster=CLUSTER, tasks=arns, WaiterConfig={"Delay": 10, "MaxAttempts": 30},
        )
        tasks = ecs.describe_tasks(cluster=CLUSTER, tasks=arns)["tasks"]
        assert len(tasks) == 2 and len({row["availabilityZone"] for row in tasks}) == 2
        for row in tasks:
            container, = row["containers"]
            if container.get("exitCode") != 0:
                raise SystemExit("BLOCK: runtime probe did not pass in " + row["availabilityZone"] + " (" + row.get("stopCode", "unknown") + ").")
            print("PASS: application secrets and verified TLS in", row["availabilityZone"])
    finally:
        if arns:
            for row in ecs.describe_tasks(cluster=CLUSTER, tasks=arns)["tasks"]:
                if row["lastStatus"] != "STOPPED":
                    ecs.stop_task(cluster=CLUSTER, task=row["taskArn"], reason="Production runtime verification cleanup")
        ecs.deregister_task_definition(taskDefinition=task)


if __name__ == "__main__":
    main()
