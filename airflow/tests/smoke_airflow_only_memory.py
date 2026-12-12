"""Measure real shared-container boot under a 2 GB cgroup; fake database only."""

import json
import os
import ssl
import subprocess
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread
from pathlib import Path
from urllib import error, parse, request

from cryptography.fernet import Fernet

IMAGE = os.environ.get("AMARIS_QA_AIRFLOW_IMAGE", "amaris-shared-airflow:test")
MEMORY_MIB = int(os.environ.get("AMARIS_QA_AIRFLOW_MEMORY_MIB", "2048"))
assert 320 <= MEMORY_MIB <= 2048
PREFIX = os.environ.get("AMARIS_QA_AIRFLOW_PREFIX", "")
assert PREFIX in ("", "/airflow")
NAME = "amaris-shared-ci"
PG = "amaris-shared-postgres-ci"
SCRIPT = "/app/ops/shared_airflow/run.py"


def docker(*args, **kwargs):
    return subprocess.run(["docker", *args], check=True, text=True, **kwargs)


def until(operation, timeout=95):
    deadline = time.monotonic() + timeout
    while True:
        try:
            return operation()
        except (AssertionError, OSError, ValueError, subprocess.CalledProcessError):
            if time.monotonic() >= deadline:
                raise
            time.sleep(3)


LEAN_CODE = "import importlib.util, os, subprocess, tempfile, signal, sys, time\nfrom pathlib import Path\nspec=importlib.util.spec_from_file_location(\"amaris_supervisor\",\"/app/ops/shared_airflow/run.py\")\nmodule=importlib.util.module_from_spec(spec)\nspec.loader.exec_module(module)\ndirectory=tempfile.TemporaryDirectory(prefix=\"amaris-airflow-\")\nenv,_=module.airflow_environment(dict(os.environ),Path(directory.name))\nprefix=os.environ.get(\"SHARED_AIRFLOW_QA_PREFIX\", \"\")\nif prefix not in (\"\", \"/airflow\"):raise ValueError(\"Unexpected QA prefix\")\nif prefix:\n    env[\"AIRFLOW__API__BASE_URL\"]=\"https://localhost:8443\"+prefix\n    env[\"AIRFLOW__CORE__EXECUTION_API_SERVER_URL\"]=\"https://localhost:8443\"+prefix+\"/execution/\"\nmodule.verify_metadata_role(dict(os.environ))\nchildren=[]\ndone=False\ndef terminate(*_):\n    global done\n    done=True\nsignal.signal(signal.SIGTERM,terminate)\nsignal.signal(signal.SIGINT,terminate)\ntry:\n    for args in ((\"api-server\",\"--host\",\"127.0.0.1\",\"--port\",\"8443\",\"--workers\",\"1\"),(\"scheduler\",),(\"dag-processor\",)):\n        children.append(subprocess.Popen([module.AIRFLOW,*args],env=env,start_new_session=True))\n    while not done:\n        if any(c.poll() is not None for c in children):\n            print(\"AIRFLOW_LEAN_CHILD_EXIT\", [c.poll() for c in children], flush=True)\n            print(\"AIRFLOW_LEAN_CGROUP_PEAK_BYTES\", Path(\"/sys/fs/cgroup/memory.peak\").read_text().strip(), flush=True)\n            print(\"AIRFLOW_LEAN_CGROUP_EVENTS\", Path(\"/sys/fs/cgroup/memory.events\").read_text().replace(\"\\n\", \";\"), flush=True)\n            raise RuntimeError(\"Airflow-only runtime lost a subprocess\")\n        time.sleep(.5)\nfinally:\n    module.stop(children)\n    directory.cleanup()\n"


class ReadinessFixture(BaseHTTPRequestHandler):
    def log_message(self, *_args):
        return

    def do_GET(self):
        if self.path != "/health/ready/":
            self.send_error(404)
            return
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"ready")


def main():
    env = dict(
        os.environ,
        SHARED_AIRFLOW_ENABLED="true",
        SHARED_AIRFLOW_QA_PREFIX=PREFIX,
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
    listener=ThreadingHTTPServer(("127.0.0.1",10000),ReadinessFixture)
    Thread(target=listener.serve_forever,daemon=True).start()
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
            "python", "-u", "-c", LEAN_CODE,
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
                    "https://localhost:8443" + PREFIX + path,
                    headers=headers,
                    data=json.dumps(data).encode() if data is not None else None,
                )
                with request.urlopen(req, context=context, timeout=15) as response:
                    return json.load(response)

            until(lambda: api("/api/v2/monitor/health"))
            if PREFIX:
                with request.urlopen("https://localhost:8443" + PREFIX + "/", context=context, timeout=12) as web:
                    assert web.status == 200
                    url = parse.urlsplit(web.geturl())
                    assert url.scheme == "https" and url.hostname == "localhost"
                    assert url.path.startswith(PREFIX + "/")
                    assert "text/html" in web.headers.get("Content-Type", "")
                    assert b"<html" in web.read().lower()
                print("TRUSTED_HTTPS_AIRFLOW_UI_RESPONDS_AT_PREFIX")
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

            until(completed, timeout=125)
            # Freeze scheduling before comparing the exact latest run in Django. A
            # new cron interval must not replace a successful snapshot during UI checks.
            docker("exec", NAME, "python", SCRIPT, "cli", "dags", "pause", "amaris_service_health")
            run_id = until(completed, timeout=125)
            run_path = dag_path + "/dagRuns/" + parse.quote(run_id, safe="")
            tasks = api(run_path + "/taskInstances", token)["task_instances"]
            assert [(task["task_id"], task["state"]) for task in tasks] == [("check_website", "success")]
            result = api(run_path + "/taskInstances/check_website/xcomEntries/return_value", token)
            assert result["value"] == "ready", "The website task did not report readiness"

            with ThreadPoolExecutor(max_workers=5) as pool:
                list(pool.map(lambda _: website(), range(30)))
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
                        "django_workers": 0,
                        "simultaneous_airflow_tasks": 1,
                        "synthetic_readiness_requests": 30,
                        "scheduled_run_id": run_id,
                        "django_admin_verified": False,
                        "production_capacity_verified": False,
                    },
                    indent=2,
                )
            )
            print(
                "PASS Airflow-only runtime in bounded memory, isolated metadata and scheduled DAG. "
                f"Peak: {peak} bytes."
            )
        docker("stop", "--time", "35", NAME)
        result = docker("inspect", NAME, "--format", "{{.State.ExitCode}}", capture_output=True)
        assert result.stdout.strip() == "0", "Container did not stop cleanly"
    except Exception:
        subprocess.run(["docker","inspect",NAME,"--format","AIRFLOW_LEAN_DOCKER_EXIT={{.State.ExitCode}} OOM={{.State.OOMKilled}}"],check=False)
        subprocess.run(["docker", "logs", "--tail", "75", NAME], check=False)
        raise
    finally:
        listener.shutdown()
        listener.server_close()
        subprocess.run(["docker", "rm", "-f", NAME, PG], check=False, stdout=subprocess.DEVNULL)


if __name__ == "__main__":
    main()