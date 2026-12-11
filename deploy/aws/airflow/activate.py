"""Activate one isolated Airflow scheduler on the existing swap-enabled staging host."""

import base64
import json
import os
import re
import secrets
import signal
import socket
import subprocess
import sys
import time
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import quote, unquote, urlsplit

import boto3
import psycopg
from botocore.exceptions import ClientError
from preflight import (
    ACCOUNT,
    ACTIVATION_SERVICE,
    CLUSTER,
    PARAMETER_ROOT,
    PARAMETERS,
    REGION,
    WEB,
    host_probe,
)
from psycopg import sql

FAMILY = "amaris-staging-airflow"
ROLE = "amaris-staging-airflow-execution"
DB = "amaris_airflow_staging"
DB_ROLE = "amaris_airflow_staging_login"
SCHEMA = "airflow_metadata"
DAG = "amaris_airflow_scheduler_health"
CONTROLLER = ("python", "/app/ops/shared_airflow/run.py", "airflow-only")
PORT = 15439
MEMORY = 416
SWAP = 128
REPO = "amaris-staging-frontend"
CA = Path(os.environ["RUNNER_TEMP"]) / "amaris-rds-ca.pem"


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def eventually(check, seconds, failure):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if value := check():
            return value
        time.sleep(4)
    raise RuntimeError(failure)


def healthy_web(ecs, alb):
    (web,) = ecs.describe_services(cluster=CLUSTER, services=[WEB])["services"]
    require(
        web["status"] == "ACTIVE" and web["runningCount"] == web["desiredCount"] == 2,
        "Staging website is degraded",
    )
    require(
        not web["pendingCount"] and len(web["deployments"]) == 1,
        "Staging website is deploying",
    )
    task_refs = ecs.list_tasks(cluster=CLUSTER, serviceName=WEB, desiredStatus="RUNNING")["taskArns"]
    tasks = ecs.describe_tasks(cluster=CLUSTER, tasks=task_refs)["tasks"]
    require(
        len(tasks) == 2
        and all(
            t.get("healthStatus") == "HEALTHY"
            and t["lastStatus"] == "RUNNING"
            and t["taskDefinitionArn"] == web["taskDefinition"]
            for t in tasks
        ),
        "Staging ECS has fewer than two healthy website tasks",
    )
    ips = {
        v["value"]
        for t in tasks
        for a in t.get("attachments", [])
        if a["type"] == "ElasticNetworkInterface" and a["status"] == "ATTACHED"
        for v in a["details"]
        if v["name"] == "privateIPv4Address"
    }
    (load_balancer,) = web["loadBalancers"]
    rule_arn = load_balancer.get("advancedConfiguration", {}).get("productionListenerRule")
    groups = [load_balancer["targetGroupArn"]]
    if rule_arn:
        (rule,) = alb.describe_rules(RuleArns=[rule_arn])["Rules"]
        (forward,) = [action for action in rule["Actions"] if action["Type"] == "forward"]
        if "ForwardConfig" in forward:
            groups = [
                target["TargetGroupArn"]
                for target in forward["ForwardConfig"]["TargetGroups"]
                if target.get("Weight", 1) > 0
            ]
        else:
            groups = [forward["TargetGroupArn"]]
    (active_group,) = groups
    live_targets = {
        row["Target"]["Id"]
        for row in alb.describe_target_health(TargetGroupArn=active_group)["TargetHealthDescriptions"]
        if row["TargetHealth"]["State"] == "healthy" and row["Target"]["Port"] == load_balancer["containerPort"]
    }
    require(
        len(ips) == 2 and live_targets == ips,
        "The active staging listener does not route to both healthy website tasks",
    )
    return web["taskDefinition"], web


def select_host(ecs, ssm, endpoint):
    refs = ecs.list_container_instances(cluster=CLUSTER, status="ACTIVE")["containerInstanceArns"]
    require(len(refs) == 2, "Expected exactly the two existing staging hosts")
    candidates = []
    for host in ecs.describe_container_instances(cluster=CLUSTER, containerInstances=refs)["containerInstances"]:
        if not host["agentConnected"]:
            continue
        resources = {entry["name"]: entry.get("integerValue", 0) for entry in host["remainingResources"]}
        readings = host_probe(ssm, host["ec2InstanceId"], endpoint)
        available = dict(re.findall(r"(MemAvailable|SwapFree): (\d+) MiB", "\n".join(readings)))
        if (
            resources.get("MEMORY", 0) >= MEMORY
            and resources.get("CPU", 0) >= 128
            and int(available.get("MemAvailable", 0)) >= MEMORY + 128
            and int(available.get("SwapFree", 0)) >= SWAP
        ):
            candidates.append(host)
    require(
        len(candidates) == 1,
        "Could not identify one existing host with measured RAM and swap headroom",
    )
    selected = candidates[0]
    placement = [
        {
            "type": "memberOf",
            "expression": f"ec2InstanceId == {selected['ec2InstanceId']}",
        }
    ]
    matches = ecs.list_container_instances(cluster=CLUSTER, filter=placement[0]["expression"])["containerInstanceArns"]
    require(
        matches == [selected["containerInstanceArn"]],
        "Airflow placement does not resolve to the selected host",
    )
    return selected, placement


def execution_role(iam, log_group):
    try:
        role = iam.get_role(RoleName=ROLE)["Role"]
    except iam.exceptions.NoSuchEntityException:
        role = iam.create_role(
            RoleName=ROLE,
            Description="Amaris staging Airflow image, dedicated metadata secrets and log stream only",
            AssumeRolePolicyDocument=json.dumps(
                {
                    "Version": "2012-10-17",
                    "Statement": [
                        {
                            "Effect": "Allow",
                            "Principal": {"Service": "ecs-tasks.amazonaws.com"},
                            "Action": "sts:AssumeRole",
                            "Condition": {
                                "StringEquals": {"aws:SourceAccount": ACCOUNT},
                                "ArnLike": {"aws:SourceArn": f"arn:aws:ecs:{REGION}:{ACCOUNT}:*"},
                            },
                        }
                    ],
                }
            ),
            Tags=[{"Key": "AmarisService", "Value": FAMILY}],
        )["Role"]
        print("Created dedicated Airflow execution role.", flush=True)
    require(
        any(
            tag["Key"] == "AmarisService" and tag["Value"] == FAMILY
            for tag in iam.list_role_tags(RoleName=ROLE)["Tags"]
        ),
        "Dedicated role name was already in use",
    )
    statements = [
        {"Effect": "Allow", "Action": "ecr:GetAuthorizationToken", "Resource": "*"},
        {
            "Effect": "Allow",
            "Action": [
                "ecr:BatchGetImage",
                "ecr:BatchCheckLayerAvailability",
                "ecr:GetDownloadUrlForLayer",
            ],
            "Resource": f"arn:aws:ecr:{REGION}:{ACCOUNT}:repository/{REPO}",
        },
        {
            "Effect": "Allow",
            "Action": "ssm:GetParameters",
            "Resource": [f"arn:aws:ssm:{REGION}:{ACCOUNT}:parameter{PARAMETER_ROOT}{name}" for name in PARAMETERS],
        },
    ]
    if log_group:
        statements.append(
            {
                "Effect": "Allow",
                "Action": ["logs:CreateLogStream", "logs:PutLogEvents"],
                "Resource": f"arn:aws:logs:{REGION}:{ACCOUNT}:log-group:{log_group}:log-stream:{FAMILY}/*",
            }
        )
    iam.put_role_policy(
        RoleName=ROLE,
        PolicyName="AmarisAirflowExecution",
        PolicyDocument=json.dumps({"Version": "2012-10-17", "Statement": statements}),
    )
    return role["Arn"]


def saved_value(ssm, name, candidate):
    path = PARAMETER_ROOT + name
    try:
        return ssm.get_parameter(Name=path, WithDecryption=True)["Parameter"]["Value"]
    except ssm.exceptions.ParameterNotFound:
        try:
            ssm.put_parameter(Name=path, Type="SecureString", Value=candidate, Overwrite=False)
            return candidate
        except ssm.exceptions.ParameterAlreadyExists:
            return ssm.get_parameter(Name=path, WithDecryption=True)["Parameter"]["Value"]


@contextmanager
def private_tunnel(instance, endpoint):
    args = [
        "aws",
        "ssm",
        "start-session",
        "--target",
        instance,
        "--document-name",
        "AWS-StartPortForwardingSessionToRemoteHost",
        "--parameters",
        json.dumps({"host": [endpoint], "portNumber": ["5432"], "localPortNumber": [str(PORT)]}),
    ]
    path = Path(os.environ["RUNNER_TEMP"]) / "amaris-rds-session.log"
    with path.open("w", encoding="utf-8") as logs:
        command = subprocess.Popen(args, stdout=logs, stderr=subprocess.STDOUT, start_new_session=True)
        try:

            def listening():
                if command.poll() is not None:
                    code = re.search(r"An error occurred \(([A-Za-z0-9]+)\)", path.read_text())
                    raise RuntimeError(
                        "AWS rejected the private PostgreSQL session" + (f" ({code[1]})" if code else "")
                    )
                try:
                    with socket.create_connection(("127.0.0.1", PORT), timeout=1):
                        return True
                except OSError:
                    return False

            eventually(listening, 50, "Private PostgreSQL session did not open")
            yield
        finally:
            if command.poll() is None:
                os.killpg(command.pid, signal.SIGTERM)
                try:
                    command.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    os.killpg(command.pid, signal.SIGKILL)
                    command.wait()
            path.unlink(missing_ok=True)


def connect(endpoint, *, dbname, user, password):
    return psycopg.connect(
        host=endpoint,
        hostaddr="127.0.0.1",
        port=PORT,
        dbname=dbname,
        user=user,
        password=password,
        sslmode="verify-full",
        sslrootcert=str(CA),
        connect_timeout=8,
        autocommit=True,
    )


def bootstrap_db(ssm, secret_id, endpoint):
    client = boto3.client("secretsmanager")
    master = json.loads(client.get_secret_value(SecretId=secret_id)["SecretString"])
    raw = secrets.token_urlsafe(48)
    address = f"postgresql://{DB_ROLE}:{quote(raw, safe='')}@{endpoint}:5432/{DB}?sslmode=verify-full"
    url = urlsplit(saved_value(ssm, PARAMETERS[0], address))
    require(
        url.hostname == endpoint and url.port == 5432 and url.path == f"/{DB}" and url.username == DB_ROLE,
        "Stored Airflow metadata credential points outside its approved database",
    )
    password = unquote(url.password or "")
    require(
        bool(password) and url.query == "sslmode=verify-full",
        "Stored Airflow metadata credential must require verified TLS",
    )
    admin = {"user": master["username"], "password": master["password"]}
    with connect(endpoint, dbname="postgres", **admin) as connection:
        if not connection.execute("SELECT 1 FROM pg_roles WHERE rolname=%s", [DB_ROLE]).fetchone():
            connection.execute(
                sql.SQL("CREATE ROLE {} LOGIN NOINHERIT NOCREATEROLE NOCREATEDB PASSWORD {}").format(
                    sql.Identifier(DB_ROLE), sql.Literal(password)
                )
            )
        if not connection.execute("SELECT 1 FROM pg_database WHERE datname=%s", [DB]).fetchone():
            connection.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(DB)))
        connection.execute(sql.SQL("REVOKE CONNECT ON DATABASE {} FROM PUBLIC").format(sql.Identifier(DB)))
        connection.execute(
            sql.SQL("GRANT CONNECT ON DATABASE {} TO {}").format(sql.Identifier(DB), sql.Identifier(DB_ROLE))
        )
        connection.execute(
            sql.SQL("ALTER ROLE {} IN DATABASE {} SET search_path TO {}, pg_catalog").format(
                sql.Identifier(DB_ROLE), sql.Identifier(DB), sql.Identifier(SCHEMA)
            )
        )
    with connect(endpoint, dbname=DB, **admin) as connection:
        connection.execute("REVOKE ALL ON SCHEMA public FROM PUBLIC")
        connection.execute(
            sql.SQL("GRANT CREATE ON DATABASE {} TO {}").format(sql.Identifier(DB), sql.Identifier(DB_ROLE))
        )
    try:
        with connect(endpoint, dbname=DB, user=DB_ROLE, password=password) as connection:
            connection.execute(sql.SQL("CREATE SCHEMA IF NOT EXISTS {}").format(sql.Identifier(SCHEMA)))
            require(
                connection.execute("SELECT current_schema()").fetchone()[0] == SCHEMA,
                "Airflow metadata role has the wrong schema",
            )
    finally:
        with connect(endpoint, dbname=DB, **admin) as connection:
            connection.execute(
                sql.SQL("REVOKE CREATE ON DATABASE {} FROM {}").format(sql.Identifier(DB), sql.Identifier(DB_ROLE))
            )
    saved_value(ssm, PARAMETERS[1], base64.urlsafe_b64encode(secrets.token_bytes(32)).decode())
    for name in PARAMETERS[2:]:
        saved_value(ssm, name, secrets.token_urlsafe(64))
    print("Airflow-only PostgreSQL role and schema verified over TLS.", flush=True)
    return password


def one_off(ecs, ref, placement, command):
    result = ecs.run_task(
        cluster=CLUSTER,
        taskDefinition=ref,
        launchType="EC2",
        count=1,
        placementConstraints=placement,
        overrides={"containerOverrides": [{"name": "airflow", "command": [*CONTROLLER, *command]}]},
        startedBy=f"airflow-setup-{os.environ['GITHUB_RUN_ID'][-12:]}",
    )
    require(
        len(result.get("tasks", [])) == 1 and not result.get("failures"),
        "Airflow setup task could not be placed",
    )
    arn = result["tasks"][0]["taskArn"]

    def stopped():
        (task,) = ecs.describe_tasks(cluster=CLUSTER, tasks=[arn])["tasks"]
        return task if task["lastStatus"] == "STOPPED" else None

    try:
        task = eventually(stopped, 200, "An Airflow setup task timed out")
        if task["containers"][0].get("exitCode") != 0:
            reason = task["containers"][0].get("reason", task.get("stoppedReason", "exit failure"))
            category = reason.partition(":")[0] if ":" in reason else "container exit failure"
            raise RuntimeError(f"Airflow setup {command[0]} failed ({category})")
        print("Airflow setup passed", " ".join(command), flush=True)
    finally:
        if not stopped():
            ecs.stop_task(cluster=CLUSTER, task=arn, reason="Airflow setup cleanup")


def main():
    require(
        boto3.client("sts").get_caller_identity()["Account"] == ACCOUNT,
        "Unexpected AWS account",
    )
    digest = os.environ["AIRFLOW_IMAGE_DIGEST"]
    require(re.fullmatch(r"sha256:[a-f0-9]{64}", digest), "Airflow image digest is missing")
    ecs, alb, ec2, rds, iam, ssm = (boto3.client(service) for service in ("ecs", "elbv2", "ec2", "rds", "iam", "ssm"))
    original, web = healthy_web(ecs, alb)
    print("Both website tasks are healthy on the active staging listener.", flush=True)
    subnets = web["networkConfiguration"]["awsvpcConfiguration"]["subnets"]
    vpcs = {record["VpcId"] for record in ec2.describe_subnets(SubnetIds=subnets)["Subnets"]}
    current = ecs.describe_services(cluster=CLUSTER, services=[ACTIVATION_SERVICE])["services"]
    require(
        not any(s["status"] == "ACTIVE" and s["desiredCount"] for s in current),
        "An Airflow ECS service is already running",
    )
    (db,) = [
        row
        for row in rds.describe_db_instances()["DBInstances"]
        if row["Engine"] == "postgres"
        and row["DBSubnetGroup"]["VpcId"] in vpcs
        and "staging" in row["DBInstanceIdentifier"].lower()
        and not row["PubliclyAccessible"]
        and row["DBInstanceStatus"] == "available"
    ]
    endpoint = db["Endpoint"]["Address"]
    host, placement = select_host(ecs, ssm, endpoint)
    print("Selected one of the existing ECS hosts with measured RAM and swap headroom.", flush=True)
    instance_id = host["ec2InstanceId"]
    instance = ec2.describe_instances(InstanceIds=[instance_id])["Reservations"][0]["Instances"][0]
    require(
        instance["VpcId"] == db["DBSubnetGroup"]["VpcId"],
        "Airflow host and database are in different VPCs",
    )
    (group,) = [sg["VpcSecurityGroupId"] for sg in db["VpcSecurityGroups"] if sg["Status"] == "active"]
    taskdef = ecs.describe_task_definition(taskDefinition=original)["taskDefinition"]
    backend = next(c for c in taskdef["containerDefinitions"] if c["name"] == "backend")
    existing_logs = backend.get("logConfiguration", {})
    log_group = (
        existing_logs.get("options", {}).get("awslogs-group") if existing_logs.get("logDriver") == "awslogs" else None
    )
    log_configuration = {"logDriver": "json-file", "options": {"max-size": "5m", "max-file": "2"}}
    if log_group:
        log_configuration = {
            "logDriver": "awslogs",
            "options": {
                "awslogs-group": log_group,
                "awslogs-region": REGION,
                "awslogs-stream-prefix": FAMILY,
                "mode": "non-blocking",
            },
        }
    role = execution_role(iam, log_group)
    ingress = [
        {
            "IpProtocol": "tcp",
            "FromPort": 5432,
            "ToPort": 5432,
            "IpRanges": [
                {
                    "CidrIp": instance["PrivateIpAddress"] + "/32",
                    "Description": "Amaris staging Airflow only",
                }
            ],
        }
    ]
    added_rule = None
    started_service = False
    keep = False
    ref = None
    try:
        try:
            added_rule = ec2.authorize_security_group_ingress(GroupId=group, IpPermissions=ingress)[
                "SecurityGroupRules"
            ][0]["SecurityGroupRuleId"]
        except ClientError as error:
            if error.response["Error"]["Code"] != "InvalidPermission.Duplicate":
                raise
        eventually(
            lambda: "RDS_TCP=reachable" in host_probe(ssm, instance_id, endpoint),
            70,
            "PostgreSQL is still unreachable from the selected host",
        )
        print("Selected host can reach the private PostgreSQL port.", flush=True)
        with private_tunnel(instance_id, endpoint):
            password = bootstrap_db(ssm, db["MasterUserSecret"]["SecretArn"], endpoint)
            image = f"{ACCOUNT}.dkr.ecr.{REGION}.amazonaws.com/{REPO}@{digest}"
            env = {
                "SERVICE_ROLE": "airflow",
                "SHARED_AIRFLOW_SCHEMA": SCHEMA,
                "SHARED_AIRFLOW_POSTGRES_CA_PEM": CA.read_text(),
            }
            containers = [
                {
                    "name": "airflow",
                    "image": image,
                    "essential": True,
                    "cpu": 128,
                    "memory": MEMORY,
                    "linuxParameters": {"maxSwap": SWAP},
                    "stopTimeout": 35,
                    "command": list(CONTROLLER),
                    "environment": [{"name": key, "value": value} for key, value in env.items()],
                    "secrets": [
                        {
                            "name": key,
                            "valueFrom": f"arn:aws:ssm:{REGION}:{ACCOUNT}:parameter{PARAMETER_ROOT}{value}",
                        }
                        for key, value in zip(
                            (
                                "SHARED_AIRFLOW_DATABASE_URL",
                                "SHARED_AIRFLOW_FERNET_KEY",
                                "SHARED_AIRFLOW_JWT_SECRET",
                                "SHARED_AIRFLOW_API_SECRET",
                            ),
                            PARAMETERS,
                            strict=True,
                        )
                    ],
                    "logConfiguration": log_configuration,
                }
            ]
            ref = ecs.register_task_definition(
                family=FAMILY,
                networkMode="bridge",
                requiresCompatibilities=["EC2"],
                executionRoleArn=role,
                runtimePlatform={
                    "cpuArchitecture": "ARM64",
                    "operatingSystemFamily": "LINUX",
                },
                containerDefinitions=containers,
            )["taskDefinition"]["taskDefinitionArn"]
            one_off(ecs, ref, placement, ("migrate",))
            one_off(ecs, ref, placement, ("cli", "dag-processor", "--num-runs", "1"))
            one_off(ecs, ref, placement, ("cli", "dags", "unpause", DAG))
            require(
                healthy_web(ecs, alb)[0] == original,
                "The website changed during Airflow setup",
            )
            select_host(ecs, ssm, endpoint)
            started = datetime.now(UTC)
            options = {
                "cluster": CLUSTER,
                "taskDefinition": ref,
                "desiredCount": 1,
                "placementConstraints": placement,
                "deploymentConfiguration": {
                    "maximumPercent": 100,
                    "minimumHealthyPercent": 0,
                    "deploymentCircuitBreaker": {"enable": True, "rollback": True},
                },
            }
            if any(service["status"] == "ACTIVE" for service in current):
                ecs.update_service(service=ACTIVATION_SERVICE, **options)
            else:
                ecs.create_service(serviceName=ACTIVATION_SERVICE, launchType="EC2", **options)
            started_service = True
            print("Airflow ECS service requested. Waiting for a real scheduled run.", flush=True)

            def verified_run():
                require(
                    healthy_web(ecs, alb)[0] == original,
                    "The website changed during Airflow verification",
                )
                (service,) = ecs.describe_services(cluster=CLUSTER, services=[ACTIVATION_SERVICE])["services"]
                require(
                    not any(d.get("rolloutState") == "FAILED" for d in service["deployments"]),
                    "Airflow deployment circuit breaker reported failure",
                )
                if service["runningCount"] != 1:
                    return False
                with connect(endpoint, dbname=DB, user=DB_ROLE, password=password) as connection:
                    return connection.execute(
                        "SELECT run_id FROM dag_run WHERE dag_id=%s AND run_type='scheduled' AND state='success' AND start_date >= %s ORDER BY start_date DESC LIMIT 1",
                        [DAG, started],
                    ).fetchone()

            (run_id,) = eventually(verified_run, 570, "No successful scheduled Airflow task was observed")
            require(
                healthy_web(ecs, alb)[0] == original,
                "Staging website changed during Airflow activation",
            )
            keep = True
            print("AIRFLOW_ACTIVE", ref.rsplit("/", 1)[-1], digest, run_id, flush=True)
    finally:
        if not keep and started_service:
            ecs.update_service(cluster=CLUSTER, service=ACTIVATION_SERVICE, desiredCount=0)
        if not keep and added_rule:
            ec2.revoke_security_group_ingress(GroupId=group, SecurityGroupRuleIds=[added_rule])
        if not keep and ref:
            ecs.deregister_task_definition(taskDefinition=ref)


if __name__ == "__main__":
    try:
        main()
    except ClientError as error:
        print(
            "Airflow AWS operation did not complete",
            error.operation_name,
            error.response["Error"]["Code"],
            file=sys.stderr,
        )
        sys.exit(1)
    except (psycopg.Error, OSError, ValueError) as error:
        print(
            "Airflow staging activation could not verify a prerequisite",
            type(error).__name__,
            file=sys.stderr,
        )
        sys.exit(1)
