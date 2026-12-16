"""Read-only RDS check through the existing staging ECS instance."""

import json
import os
import subprocess
from urllib.parse import urlsplit

import boto3
import psycopg
from provision import ACCOUNT, CLUSTER, DATABASE, LOCAL_PORT, PARAMETER, REGION, ROLE, require, wait_for_tunnel


def main():
    session = boto3.Session(region_name=REGION)
    require(session.client("sts").get_caller_identity()["Account"] == ACCOUNT, "Unexpected staging account")
    ssm, ecs = session.client("ssm"), session.client("ecs")
    url = ssm.get_parameter(Name=PARAMETER, WithDecryption=True)["Parameter"]["Value"]
    endpoint = urlsplit(url)
    require(endpoint.hostname.endswith(".eu-north-1.rds.amazonaws.com") and endpoint.path == "/" + DATABASE
            and endpoint.username == ROLE, "Unexpected staging database connection")
    running = ecs.list_tasks(cluster=CLUSTER, serviceName="amaris-web-staging-stateless")["taskArns"]
    tasks = ecs.describe_tasks(cluster=CLUSTER, tasks=running)["tasks"]
    task = next(t for t in tasks if t["lastStatus"] == "RUNNING" and t["healthStatus"] == "HEALTHY")
    host, = ecs.describe_container_instances(
        cluster=CLUSTER, containerInstances=[task["containerInstanceArn"]],
    )["containerInstances"]
    args = ["aws", "ssm", "start-session", "--region", REGION, "--target", host["ec2InstanceId"],
            "--document-name", "AWS-StartPortForwardingSessionToRemoteHost", "--parameters",
            json.dumps({"host": [endpoint.hostname], "portNumber": [str(endpoint.port)],
                        "localPortNumber": [str(LOCAL_PORT)]})]
    with subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) as tunnel:
        try:
            wait_for_tunnel(tunnel)
            with psycopg.connect(url, hostaddr="127.0.0.1", port=LOCAL_PORT, sslmode="verify-full",
                                 sslrootcert=os.environ["RDS_CA_FILE"], connect_timeout=4) as conn:
                tls, = conn.execute("SELECT ssl FROM pg_stat_ssl WHERE pid = pg_backend_pid()").fetchone()
                require(tls, "RDS TLS missing")
                records = conn.execute("""
                    SELECT task_name, state, count(*)
                    FROM amaris_celery.task_run
                    WHERE updated_at >= now() - interval '30 minutes'
                      AND task_name ~ '^[A-Za-z0-9_.]+$'
                    GROUP BY task_name, state
                    ORDER BY task_name, state
                    LIMIT 50
                """).fetchall()
                print("RDS_CELERY_HISTORY_TLS_OK", flush=True)
                for name, state, count in records:
                    print("RDS_CELERY_HISTORY_RECENT", name, state, count, flush=True)
                matches = conn.execute("""
                    SELECT task_id, state, first_seen_at, updated_at
                    FROM amaris_celery.task_run
                    WHERE task_name = 'celery.accumulate'
                      AND task_id ~ '^celery-history-check-[a-f0-9-]{36}
        except psycopg.Error as exc:
            print("RDS Celery history connection failed", type(exc).__name__, exc.sqlstate or "unknown")
            raise SystemExit(1) from None
        finally:
            tunnel.terminate()
            tunnel.wait(timeout=5)


if __name__ == "__main__":
    main()

                      AND updated_at > now() - interval '20 minutes'
                    ORDER BY updated_at DESC LIMIT 1
                """).fetchone()
                if matches:
                    print("RDS_CELERY_SYNTHETIC", *matches)
                else:
                    print("RDS_CELERY_SYNTHETIC_PENDING")
        except psycopg.Error as exc:
            print("RDS Celery history connection failed", type(exc).__name__, exc.sqlstate or "unknown")
            raise SystemExit(1) from None
        finally:
            tunnel.terminate()
            tunnel.wait(timeout=5)


if __name__ == "__main__":
    main()
