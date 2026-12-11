"""Measure real shared-container boot under a 2 GB cgroup; fake database only."""

import json
import os
import ssl
import subprocess
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib import error, parse, request

from cryptography.fernet import Fernet

IMAGE = os.environ.get("AMARIS_QA_AIRFLOW_IMAGE", "amaris-shared-airflow:test")
MEMORY_MIB = int(os.environ.get("AMARIS_QA_AIRFLOW_MEMORY_MIB", "2048"))
assert 768 <= MEMORY_MIB <= 2048
NAME = "amaris-shared-ci"
PG = "amaris-shared-postgres-ci"
SCRIPT = "/app/ops/shared_airflow/run.py"


def docker(*args, **kwargs):
    return subprocess.run(["docker", *args], check=True, text=True, **kwargs)


def until(operation, timeout=180):
    deadline = time.monotonic() + timeout
    while True:
        try:
            return operation()
        except (AssertionError, OSError, ValueError, subprocess.CalledProcessError):
            if time.monotonic() >= deadline:
                raise
            time.sleep(3)


def main():
    env = dict(
        os.environ,
        SHARED_AIRFLOW_ENABLED="true",
        SHARED_AIRFLOW_SCHEMA="amaris_airflow",
        SHARED_AIRFLOW_DATABASE_URL="postgresql://airflow_ci:ci-only-password@localhost:5433/amaris?sslmode=prefer",
        SHARED_AIRFLOW_FERNET_KEY=Fernet.generate_key().decode(),
        SHARED_AIRFLOW_JWT_SECRET="ci-only-jwt",
        SHARED_AIRFLOW_API_SECRET="ci-only-api",
        DATABASE_URL="postgresql://django_ci:ci-only-password@localhost:5433/amaris",
        DJANGO_DEBUG="false",
        DJANGO_SECRET_KEY="ci-only-django-secret-value",
        DATABASE_SSL_REQUIRED="false",
        DJANGO_ALLOWED_HOSTS="localhost,127.0.0.1",
        PORT="10000",
        WEB_CONCURRENCY="1",
        SERVICE_ROLE="ci",
    )
    flags = [
        item
        for k in env
        if k.startswith(("SHARED_AIRFLOW_", "DJANGO_", "DATABASE_")) or k in {"PORT", "WEB_CONCURRENCY", "SERVICE_ROLE"}
        for item in ("-e", k)
    ]
    try:
        docker(
            "run",
            "-d",
            "--name",
            PG,
            "-p",
            "5433:5432",
            "-e",
            "POSTGRES_PASSWORD=ci-only-password",
            "-e",
            "POSTGRES_DB=amaris",
            "postgres:17-alpine",
        )
        until(lambda: docker("exec", PG, "pg_isready", "-U", "postgres", stdout=subprocess.DEVNULL))
        docker(
            "exec",
            "-i",
            PG,
            "psql",
            "-U",
            "postgres",
            "-d",
            "amaris",
            "-v",
            "ON_ERROR_STOP=1",
            input="""
            REVOKE CREATE ON SCHEMA public FROM PUBLIC;
            CREATE ROLE django_ci LOGIN PASSWORD 'ci-only-password';
            GRANT CREATE ON SCHEMA public TO django_ci;
            CREATE TABLE public.synthetic_student (id integer);
            GRANT SELECT ON public.synthetic_student TO django_ci;
            CREATE ROLE airflow_ci LOGIN PASSWORD 'ci-only-password';
            CREATE SCHEMA amaris_airflow AUTHORIZATION airflow_ci;
            ALTER ROLE airflow_ci IN DATABASE amaris SET search_path = amaris_airflow, pg_catalog;
        """,
        )
        docker("run", "--rm", "--network", "host", *flags, IMAGE, "python", SCRIPT, "migrate", env=env)
        # All four processes share ONE cgroup and ONE existing-size allocation.
        docker(
            "run",
            "-d",
            "--name",
            NAME,
            "--network",
            "host",
            "--memory",
            f"{MEMORY_MIB}m",
            "--memory-swap",
            f"{MEMORY_MIB}m",
            *flags,
            IMAGE,
            env=env,
        )

        def website():
            req = request.Request("http://localhost:10000/health/ready/", headers={"X-Forwarded-Proto": "https"})
            with request.urlopen(req, timeout=15) as response:
                assert response.status == 200

        until(website)
        with tempfile.TemporaryDirectory() as directory:
            ca = Path(directory) / "ca.pem"

            def certificate():
                result = docker(
                    "exec",
                    NAME,
                    "python",
                    "-c",
                    "from pathlib import Path; print(next(Path('/tmp').glob('amaris-airflow-*/local-ca.pem')))",
                    capture_output=True,
                )
                ca_path = result.stdout.strip()
                docker("cp", f"{NAME}:{ca_path}", str(ca))
                return ca_path

            ca_path = until(certificate)
            context = ssl.create_default_context(cafile=str(ca))

            def api(path, token=None, data=None):
                headers = {"Content-Type": "application/json"}
                if token:
                    headers["Authorization"] = "Bearer " + token
                req = request.Request(
                    "https://localhost:8443" + path,
                    headers=headers,
                    data=json.dumps(data).encode() if data is not None else None,
                )
                with request.urlopen(req, context=context, timeout=15) as response:
                    return json.load(response)

            until(lambda: api("/api/v2/monitor/health"))
            docker(
                "exec",
                NAME,
                "python",
                SCRIPT,
                "cli",
                "users",
                "create",
                "--username",
                "ci-viewer",
                "--firstname",
                "CI",
                "--lastname",
                "Viewer",
                "--role",
                "Viewer",
                "--email",
                "ci@example.invalid",
                "--password",
                "ci-only-password",
            )
            token = api("/auth/token", data={"username": "ci-viewer", "password": "ci-only-password"})["access_token"]
            dag_path = "/api/v2/dags/amaris_service_health"
            assert until(lambda: api(dag_path, token))["is_paused"], "DAG must start paused in the shared image"
            for expected, path, bearer, payload in (
                (401, dag_path, None, None),
                (403, dag_path + "/dagRuns", token, {"logical_date": None}),
            ):
                try:
                    api(path, bearer, data=payload)
                except error.HTTPError as exc:
                    assert exc.code == expected, f"Expected HTTP {expected}, got {exc.code}"
                else:
                    raise AssertionError(f"Airflow should have returned HTTP {expected}")
            result = docker(
                "exec",
                PG,
                "psql",
                "-U",
                "postgres",
                "-d",
                "amaris",
                "-Atc",
                "SELECT count(*) FROM pg_tables WHERE schemaname='public' AND tablename <> 'synthetic_student'",
                capture_output=True,
            )
            assert result.stdout.strip() == "0", "Airflow or FAB created tables outside the private schema"
            docker("exec", NAME, "python", "manage.py", "migrate", "--noinput")
            docker("exec", NAME, "python", "manage.py", "collectstatic", "--noinput")
            docker("exec", NAME, "python", SCRIPT, "cli", "dags", "unpause", "amaris_service_health")

            def completed():
                health = api("/api/v2/monitor/health", token)
                for component in ("metadatabase", "scheduler", "dag_processor"):
                    assert health[component]["status"] == "healthy", f"{component} is unhealthy"
                runs = api(dag_path + "/dagRuns?limit=1&order_by=-start_date", token)["dag_runs"]
                assert runs, "The scheduler has yet to create a run"
                run = runs[0]
                assert run["run_type"] == "scheduled", "Expected a real scheduled run"
                assert run["state"] == "success", f"Scheduled run state: {run['state']}"
                return run["dag_run_id"]

            until(completed, timeout=240)
            # Freeze scheduling before comparing the exact latest run in Django. A
            # new cron interval must not replace a successful snapshot during UI checks.
            docker("exec", NAME, "python", SCRIPT, "cli", "dags", "pause", "amaris_service_health")
            run_id = until(completed, timeout=240)
            run_path = dag_path + "/dagRuns/" + parse.quote(run_id, safe="")
            tasks = api(run_path + "/taskInstances", token)["task_instances"]
            assert [(task["task_id"], task["state"]) for task in tasks] == [("check_website", "success")]
            result = api(run_path + "/taskInstances/check_website/xcomEntries/return_value", token)
            assert result["value"] == "ready", "The website task did not report readiness"

            with ThreadPoolExecutor(max_workers=5) as pool:
                list(pool.map(lambda _: website(), range(30)))
            docker(
                "exec",
                "-i",
                "-e",
                "AIRFLOW_MONITORING_ENABLED=true",
                "-e",
                "AIRFLOW_API_BASE_URL=https://localhost:8443",
                "-e",
                f"AIRFLOW_API_CA_CERT_FILE={ca_path}",
                "-e",
                "AIRFLOW_API_TOKEN",
                "-e",
                "AIRFLOW_CI_RUN_ID",
                NAME,
                "python",
                "manage.py",
                "shell",
                env=dict(os.environ, AIRFLOW_API_TOKEN=token, AIRFLOW_CI_RUN_ID=run_id),
                input="""
import os
from django.contrib.auth import get_user_model
from django.test import Client

path = "/admin/airflow/amaris_service_health/"
for is_superuser in (True, False):
    client = Client(HTTP_HOST="localhost", HTTP_X_FORWARDED_PROTO="https")
    assert client.get(path).status_code == 302
    user = get_user_model().objects.create(
        username=f"airflow-ci-{is_superuser}", is_staff=True, is_superuser=is_superuser
    )
    client.force_login(user)
    response = client.get(path)
    assert response.status_code == (200 if is_superuser else 403), response.status_code
    if is_superuser:
        for marker in (os.environ["AIRFLOW_CI_RUN_ID"], "check_website", "aw-state--success"):
            assert marker.encode() in response.content, marker
        assert client.post(path).status_code == 405
""",
            )
            memory = docker(
                "exec",
                NAME,
                "python",
                "-c",
                "from pathlib import Path; print(Path('/sys/fs/cgroup/memory.peak').read_text())",
                capture_output=True,
            )
            peak = int(memory.stdout.strip())
            inspect = docker("inspect", NAME, "--format", "{{.State.OOMKilled}}", capture_output=True)
            assert inspect.stdout.strip() == "false", "Combined container was OOM killed"
            assert peak < MEMORY_MIB * 1024**2
            Path("artifacts/shared-airflow").mkdir(parents=True, exist_ok=True)
            Path("artifacts/shared-airflow/memory.json").write_text(
                json.dumps(
                    {
                        "limit_bytes": 2 * 1024**3,
                        "peak_bytes": peak,
                        "django_workers": 1,
                        "simultaneous_airflow_tasks": 1,
                        "synthetic_readiness_requests": 30,
                        "scheduled_run_id": run_id,
                        "django_admin_verified": True,
                        "production_capacity_verified": False,
                    },
                    indent=2,
                )
            )
            print(
                "PASS shared Docker image, isolated metadata/FAB schema, scheduled DAG, read-only API, "
                "and Django Admin. "
                f"Peak: {peak} bytes."
            )
        docker("stop", "--time", "35", NAME)
        result = docker("inspect", NAME, "--format", "{{.State.ExitCode}}", capture_output=True)
        assert result.stdout.strip() == "0", "Container did not stop cleanly"
    except Exception:
        subprocess.run(["docker", "logs", "--tail", "70", NAME], check=False)
        raise
    finally:
        subprocess.run(["docker", "rm", "-f", NAME, PG], check=False, stdout=subprocess.DEVNULL)


if __name__ == "__main__":
    main()