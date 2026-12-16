"""Provision only the dedicated task-history database on the existing staging RDS."""

import json
import os
import re
import secrets
import socket
import subprocess
import time
from pathlib import Path
from urllib.parse import quote, unquote, urlsplit

import boto3
import psycopg
from psycopg import sql

ACCOUNT = "110156539003"
REGION = "eu-north-1"
CLUSTER = "amaris-ecs-staging"
DATABASE = "amaris_celery_history"
ROLE = "amaris_celery_runtime"
PARAMETER = "/amaris/staging/celery/history-database-url"
LOCAL_PORT = 15483


def require(condition, message):
    if not condition:
        raise SystemExit(message)


def connect(host, port, ca, user, password, database):
    return psycopg.connect(
        host=host, hostaddr="127.0.0.1", port=port, sslmode="verify-full", sslrootcert=ca,
        connect_timeout=5, user=user, password=password, dbname=database, autocommit=True,
        options="-c statement_timeout=10000 -c lock_timeout=4000",
    )


def wait_for_tunnel(process):
    for _ in range(40):
        require(process.poll() is None, "The Systems Manager port forwarding session did not start")
        try:
            with socket.create_connection(("127.0.0.1", LOCAL_PORT), timeout=0.25):
                return
        except OSError:
            time.sleep(0.25)
    raise SystemExit("The Systems Manager port forwarding session did not become ready")


def provision(session, database, instance):
    ssm = session.client("ssm")
    rds_master = session.client("secretsmanager").get_secret_value(
        SecretId=database["MasterUserSecret"]["SecretArn"],
    )
    master = json.loads(rds_master["SecretString"])
    endpoint = database["Endpoint"]
    host, port = endpoint["Address"], endpoint["Port"]
    require(host.endswith(".eu-north-1.rds.amazonaws.com"), "Unexpected RDS hostname")
    ca = os.environ["RDS_CA_FILE"]
    try:
        existing = ssm.get_parameter(Name=PARAMETER, WithDecryption=True)["Parameter"]["Value"]
    except ssm.exceptions.ParameterNotFound:
        existing = None
    if existing:
        url = urlsplit(existing)
        require(
            (url.scheme, url.hostname, url.port, url.username, url.path)
            == ("postgresql", host, port, ROLE, "/" + DATABASE) and url.password and not url.query,
            "The existing history parameter points outside the expected database",
        )
    password = unquote(url.password) if existing else secrets.token_urlsafe(36)
    command = [
        "aws", "ssm", "start-session", "--region", REGION, "--target", instance,
        "--document-name", "AWS-StartPortForwardingSessionToRemoteHost", "--parameters",
        json.dumps({"host": [host], "portNumber": [str(port)], "localPortNumber": [str(LOCAL_PORT)]}),
    ]
    with subprocess.Popen(command, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) as tunnel:
        try:
            wait_for_tunnel(tunnel)
            admin = [host, LOCAL_PORT, ca, master["username"], master["password"]]
            with connect(*admin, "postgres") as conn:
                if not conn.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (ROLE,)).fetchone():
                    conn.execute(sql.SQL("CREATE ROLE {} LOGIN").format(sql.Identifier(ROLE)))
                if not existing:
                    conn.execute(sql.SQL("ALTER ROLE {} PASSWORD {}").format(
                        sql.Identifier(ROLE), sql.Literal(password),
                    ))
                if not conn.execute("SELECT 1 FROM pg_database WHERE datname = %s", (DATABASE,)).fetchone():
                    conn.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(DATABASE)))
                conn.execute(sql.SQL("REVOKE ALL ON DATABASE {} FROM PUBLIC").format(sql.Identifier(DATABASE)))
                conn.execute(sql.SQL("GRANT CONNECT ON DATABASE {} TO {}").format(
                    sql.Identifier(DATABASE), sql.Identifier(ROLE),
                ))

            with connect(*admin, DATABASE) as conn:
                schema = Path("backend/ops/celery_history/schema.sql").read_text()
                conn.execute(schema)
                conn.execute(sql.SQL("GRANT USAGE ON SCHEMA amaris_celery TO {}").format(sql.Identifier(ROLE)))
                conn.execute(sql.SQL(
                    "GRANT SELECT, INSERT, UPDATE ON amaris_celery.task_run TO {}",
                ).format(sql.Identifier(ROLE)))
                conn.execute("REVOKE CREATE ON SCHEMA public FROM PUBLIC")

            with connect(host, LOCAL_PORT, ca, ROLE, password, DATABASE) as conn:
                require(conn.execute("SELECT ssl FROM pg_stat_ssl WHERE pid=pg_backend_pid()").fetchone() == (True,),
                        "TLS was not active in the ledger runtime connection")
                require(conn.execute("""
                    SELECT NOT has_schema_privilege('amaris_celery', 'CREATE')
                       AND NOT has_table_privilege('amaris_celery.task_run', 'DELETE,TRUNCATE')
                       AND has_table_privilege('amaris_celery.task_run', 'SELECT')
                       AND has_table_privilege('amaris_celery.task_run', 'INSERT')
                       AND has_table_privilege('amaris_celery.task_run', 'UPDATE')
                    """).fetchone() == (True,), "The ledger role has unexpected privileges")
            if not existing:
                ssm.put_parameter(
                    Name=PARAMETER, Type="SecureString",
                    Value=f"postgresql://{ROLE}:{quote(password, safe='')}@{host}:{port}/{DATABASE}",
                    Description="Private Stockholm staging RDS connection for Celery task history",
                    Tags=[{"Key": "Environment", "Value": "staging"}],
                )
            print("CELERY_HISTORY_RDS_PROVISIONED tls=verified runtime=select_insert_update", flush=True)
        except psycopg.Error as exc:
            # Connection and SQL errors can include credentials and endpoint details.
            print(f"RDS operation failed: {type(exc).__name__}; SQLSTATE={exc.sqlstate or 'unknown'}", flush=True)
            raise SystemExit(1) from None
        finally:
            tunnel.terminate()
            try:
                tunnel.wait(timeout=5)
            except subprocess.TimeoutExpired:
                tunnel.kill()


def main():
    session = boto3.Session(region_name=REGION)
    require(session.client("sts").get_caller_identity()["Account"] == ACCOUNT, "Unexpected AWS account")
    ecs = session.client("ecs")
    services = ecs.describe_services(cluster=CLUSTER, services=["amaris-web-staging-stateless"])["services"]
    require(len(services) == 1 and services[0]["status"] == "ACTIVE", "Staging web service is unavailable")
    tasks = ecs.list_tasks(cluster=CLUSTER, serviceName=services[0]["serviceName"])["taskArns"]
    require(len(tasks) == 2, "Expected two running Stockholm staging web tasks")
    task_details = ecs.describe_tasks(cluster=CLUSTER, tasks=tasks)["tasks"]
    host_arns = sorted({task["containerInstanceArn"] for task in task_details if task["lastStatus"] == "RUNNING"})
    hosts = ecs.describe_container_instances(cluster=CLUSTER, containerInstances=host_arns)["containerInstances"]
    require(bool(hosts), "No running Stockholm ECS hosts")
    instance = hosts[0]["ec2InstanceId"]
    rows = session.client("ec2").describe_instances(InstanceIds=[instance])["Reservations"]
    vpc, = [host["VpcId"] for row in rows for host in row["Instances"]]
    rds = session.client("rds")
    databases = [
        db for page in rds.get_paginator("describe_db_instances").paginate() for db in page["DBInstances"]
        if db["DBSubnetGroup"]["VpcId"] == vpc and db["Engine"] == "postgres"
        and re.search(r"stag(?:e|ing)", db["DBInstanceIdentifier"])
    ]
    require(len(databases) == 1, "Expected one private staging RDS instance")
    database, = databases
    tags = rds.list_tags_for_resource(ResourceName=database["DBInstanceArn"])["TagList"]
    require(
        not database.get("PubliclyAccessible") and database["DBInstanceStatus"] == "available"
        and database.get("MasterUserSecret") and any(
            t["Key"].lower() in {"environment", "stage"} and t["Value"].lower() == "staging" for t in tags
        ), "RDS scope, privacy or readiness check failed",
    )
    provision(session, database, instance)


if __name__ == "__main__":
    main()
