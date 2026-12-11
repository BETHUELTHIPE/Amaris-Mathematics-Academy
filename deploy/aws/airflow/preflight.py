"""Inspect existing staging capacity and the narrow access needed to activate Airflow."""

import json
import re
import shlex
import time

import boto3
from botocore.exceptions import ClientError

ACCOUNT = "110156539003"
REGION = "eu-north-1"
CLUSTER = "amaris-ecs-staging"
WEB = "amaris-web-staging-stateless"
ACTIVATION_SERVICE = "amaris-staging-airflow"
PARAMETER_ROOT = "/amaris/aws-staging/airflow/"
PARAMETERS = ("metadata-database-url", "fernet-key", "jwt-secret", "api-secret")


def permissions(iam, principal, label, resource, *actions):
    try:
        evaluation = iam.simulate_principal_policy(
            PolicySourceArn=principal,
            ActionNames=list(actions),
            ResourceArns=[resource],
            ContextEntries=[
                {
                    "ContextKeyName": "aws:RequestedRegion",
                    "ContextKeyType": "string",
                    "ContextKeyValues": [REGION],
                },
                {
                    "ContextKeyName": "iam:PassedToService",
                    "ContextKeyType": "string",
                    "ContextKeyValues": ["ecs-tasks.amazonaws.com"],
                },
                {
                    "ContextKeyName": "aws:SecureTransport",
                    "ContextKeyType": "boolean",
                    "ContextKeyValues": ["true"],
                },
            ],
        )["EvaluationResults"]
        print(
            "AIRFLOW_ACCESS",
            label,
            {entry["EvalActionName"]: entry["EvalDecision"] for entry in evaluation},
        )
    except ClientError as error:
        print("AIRFLOW_ACCESS", label, error.response["Error"]["Code"])


def host_probe(ssm, host, db_address):
    assert re.fullmatch(r"[a-z0-9.-]+\.eu-north-1\.rds\.amazonaws\.com", db_address)
    commands = [
        "awk '/^MemAvailable:|^SwapFree:/ {print $1, int($2/1024), \"MiB\"}' /proc/meminfo",
        (
            f"if timeout 4 bash -c {shlex.quote(f'true >/dev/tcp/{db_address}/5432')} 2>/dev/null; "
            "then echo RDS_TCP=reachable; else echo RDS_TCP=blocked; fi"
        ),
    ]
    request = ssm.send_command(
        InstanceIds=[host],
        DocumentName="AWS-RunShellScript",
        Comment="Read-only Airflow staging RAM, swap and private PostgreSQL connectivity",
        Parameters={"commands": commands, "executionTimeout": ["15"]},
        TimeoutSeconds=35,
    )["Command"]["CommandId"]
    for _ in range(23):
        try:
            v = ssm.get_command_invocation(CommandId=request, InstanceId=host)
        except ssm.exceptions.InvocationDoesNotExist:
            time.sleep(2)
            continue
        if v["Status"] == "Success":
            return v["StandardOutputContent"].splitlines()
        if v["Status"] not in {"Pending", "InProgress", "Delayed"}:
            return [f"inspection status {v['Status']}"]
        time.sleep(2)
    return ["inspection timed out"]


def main():
    identity = boto3.client("sts").get_caller_identity()
    assert identity["Account"] == ACCOUNT
    ecs = boto3.client("ecs")
    iam = boto3.client("iam")
    ssm = boto3.client("ssm")
    ec2 = boto3.client("ec2")
    rds = boto3.client("rds")
    services = ecs.describe_services(
        cluster=CLUSTER, services=[WEB, ACTIVATION_SERVICE]
    )["services"]
    (web,) = [service for service in services if service["serviceName"] == WEB]
    assert (
        web["status"] == "ACTIVE"
        and web["runningCount"] == web["desiredCount"] == 2
        and not web["pendingCount"]
    )
    print(
        "AIRFLOW_WEB_HEALTHY",
        web["taskDefinition"].rsplit("/", 1)[-1],
        web["runningCount"],
    )
    for service in services:
        if service["serviceName"] == ACTIVATION_SERVICE:
            print(
                "AIRFLOW_SERVICE",
                service["status"],
                service["runningCount"],
                service["desiredCount"],
            )

    task = ecs.describe_task_definition(taskDefinition=web["taskDefinition"])[
        "taskDefinition"
    ]
    networks = web["networkConfiguration"]["awsvpcConfiguration"]
    vpcs = {
        subnet["VpcId"]
        for subnet in ec2.describe_subnets(SubnetIds=networks["subnets"])["Subnets"]
    }
    (database,) = [
        row
        for row in rds.describe_db_instances()["DBInstances"]
        if row["Engine"] == "postgres"
        and row["DBSubnetGroup"]["VpcId"] in vpcs
        and "staging" in row["DBInstanceIdentifier"].lower()
        and not row["PubliclyAccessible"]
        and row["DBInstanceStatus"] == "available"
        and row["Endpoint"]["Port"] == 5432
    ]
    principal = identity["Arn"]
    if ":assumed-role/" in principal:
        role_name = principal.split(":assumed-role/", 1)[1].split("/", 1)[0]
        principal = iam.get_role(RoleName=role_name)["Role"]["Arn"]

    for name in PARAMETERS:
        parameter = f"arn:aws:ssm:{REGION}:{ACCOUNT}:parameter{PARAMETER_ROOT}{name}"
        permissions(
            iam,
            task["executionRoleArn"],
            f"read {name}",
            parameter,
            "ssm:GetParameters",
        )
        permissions(
            iam,
            principal,
            f"manage {name}",
            parameter,
            "ssm:PutParameter",
            "ssm:GetParameter",
        )
    permissions(
        iam,
        principal,
        "scope existing execution role",
        task["executionRoleArn"],
        "iam:PutRolePolicy",
    )
    dedicated_role = f"arn:aws:iam::{ACCOUNT}:role/amaris-staging-airflow-execution"
    permissions(
        iam,
        principal,
        "dedicated execution role",
        dedicated_role,
        "iam:CreateRole",
        "iam:PutRolePolicy",
        "iam:PassRole",
    )
    permissions(
        iam,
        principal,
        "RDS initial setup",
        database["MasterUserSecret"]["SecretArn"],
        "secretsmanager:GetSecretValue",
    )

    hosts = ecs.list_container_instances(cluster=CLUSTER, status="ACTIVE")[
        "containerInstanceArns"
    ]
    assert len(hosts) == 2
    for slot, host in enumerate(
        ecs.describe_container_instances(cluster=CLUSTER, containerInstances=hosts)[
            "containerInstances"
        ],
        1,
    ):
        assert host["agentConnected"]
        remaining = {
            row["name"]: row["integerValue"]
            for row in host["remainingResources"]
            if row["name"] in ("CPU", "MEMORY")
        }
        print(
            "AIRFLOW_HOST_CAPACITY",
            slot,
            json.dumps(remaining),
            host_probe(ssm, host["ec2InstanceId"], database["Endpoint"]["Address"]),
        )


if __name__ == "__main__":
    main()
