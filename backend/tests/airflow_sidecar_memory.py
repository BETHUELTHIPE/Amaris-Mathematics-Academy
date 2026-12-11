"""Run the immutable Airflow sidecar in the same cgroup size as the staging candidate."""

import base64
import json
import os
import re
import secrets
import subprocess
import tempfile
import time
from collections import Counter
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread

IMAGE = "amaris-airflow:sidecar-ci"
PG = os.environ["AMARIS_QA_POSTGRES_CONTAINER"]
PORT = 10000
ENTRYPOINT = ("python", "/app/ops/shared_airflow/run.py", "airflow-only")
PUBLISHED_DAGS = (
    "amaris_service_health",
    "amaris_churn",
    "amaris_student_churn_followups",
    "amaris_airflow_scheduler_health",
)
PATHS = (
    "/health/ready/",
    "/internal/airflow/refresh-churn/",
    "/internal/airflow/student-churn-followups/",
)


def docker(*args, **kwargs):
    return subprocess.run(["docker", *args], check=True, text=True, **kwargs)


def sql(database, statement):
    return docker(
        "exec",
        "-i",
        PG,
        "psql",
        "-U",
        "postgres",
        "-d",
        database,
        "-At",
        "-v",
        "ON_ERROR_STOP=1",
        input=statement,
        stdout=subprocess.PIPE,
    ).stdout.strip()


def test_budget(memory, swap, fixtures):
    name = f"amaris-airflow-{memory}m"
    db = f"airflow_{memory}"
    role = f"scheduler_{memory}"
    sql(
        "postgres",
        f"CREATE ROLE {role} LOGIN PASSWORD 'disposable'; CREATE DATABASE {db};",
    )
    sql(
        db,
        f"""
        REVOKE CREATE ON SCHEMA public FROM PUBLIC;
        CREATE TABLE public.synthetic_application (id integer);
        CREATE SCHEMA airflow_metadata AUTHORIZATION {role};
        ALTER ROLE {role} IN DATABASE {db} SET search_path=airflow_metadata, pg_catalog;
    """,
    )
    key = secrets.token_urlsafe(40)
    settings = {
        "SHARED_AIRFLOW_SCHEMA": "airflow_metadata",
        "SHARED_AIRFLOW_DATABASE_URL": f"postgresql://{role}:disposable@127.0.0.1:5433/{db}",
        "SHARED_AIRFLOW_FERNET_KEY": base64.urlsafe_b64encode(secrets.token_bytes(32)).decode(),
        "SHARED_AIRFLOW_JWT_SECRET": secrets.token_urlsafe(64),
        "SHARED_AIRFLOW_API_SECRET": secrets.token_urlsafe(40),
        "AMARIS_CHURN_REFRESH_KEY": key,
        "SERVICE_ROLE": "airflow",
        "PORT": str(PORT),
    }
    flags = ["--network", "host", "-v", f"{fixtures}:/app/ops/shared_airflow/dags:ro"]
    for setting in settings:
        flags.extend(("-e", setting))
    env = dict(os.environ, **settings)
    received = Counter()

    class Fixture(BaseHTTPRequestHandler):
        def reply(self, content):
            self.send_response(200)
            self.end_headers()
            self.wfile.write(content)
            received[self.path] += 1

        def do_GET(self):
            if self.path == PATHS[0]:
                self.reply(b"ready")
            else:
                self.send_error(404)

        def do_POST(self):
            if self.path in PATHS[1:] and self.headers.get("X-Amaris-Churn-Key") == key:
                self.reply(b"{}")
            else:
                self.send_error(404)

        def log_message(self, *_args):
            return

    listener = ThreadingHTTPServer(("127.0.0.1", PORT), Fixture)
    Thread(target=listener.serve_forever, daemon=True).start()
    result = {
        "limit_mib": memory,
        "swap_limit_mib": swap,
        "scheduled_dags": [],
        "passed": False,
    }
    try:
        # Keep administrative CLI invocations outside the running sidecar's cgroup.
        for command in (("migrate",), ("cli", "dag-processor", "--num-runs", "1")):
            docker(
                "run",
                "--rm",
                *flags,
                IMAGE,
                *ENTRYPOINT,
                *command,
                env=env,
                stdout=subprocess.DEVNULL,
            )
        schema = "airflow_metadata"
        assert sql(db, f"SELECT count(*) FROM {schema}.import_error;") == "0"
        assert set(sql(db, f"SELECT dag_id FROM {schema}.dag;").splitlines()) == set(PUBLISHED_DAGS)
        assert sql(db, "SELECT count(*) FROM pg_tables WHERE schemaname='public';") == "1"
        sql(db, f"UPDATE {schema}.dag SET is_paused=false;")
        docker(
            "run",
            "-d",
            "--name",
            name,
            "--memory",
            f"{memory}m",
            "--memory-swap",
            f"{memory + swap}m",
            *flags,
            IMAGE,
            *ENTRYPOINT,
            env=env,
            stdout=subprocess.DEVNULL,
        )
        deadline = time.monotonic() + 130
        while time.monotonic() < deadline:
            status = docker("inspect", name, "--format", "{{.State.Status}}", capture_output=True).stdout.strip()
            if status != "running":
                break
            runs = sql(
                db,
                f"SELECT DISTINCT dag_id FROM {schema}.dag_run WHERE run_type='scheduled' AND state='success';",
            )
            result["scheduled_dags"] = sorted(runs.splitlines())
            peak = docker("exec", name, "cat", "/sys/fs/cgroup/memory.peak", capture_output=True)
            result["peak_bytes"] = int(peak.stdout)
            if set(result["scheduled_dags"]) == set(PUBLISHED_DAGS) and all(received[path] for path in PATHS):
                events = docker(
                    "exec",
                    name,
                    "cat",
                    "/sys/fs/cgroup/memory.events",
                    capture_output=True,
                ).stdout
                result["oom_kills"] = int(dict(line.split() for line in events.splitlines())["oom_kill"])
                assert result["oom_kills"] == 0
                limits = docker(
                    "exec",
                    name,
                    "cat",
                    "/sys/fs/cgroup/memory.max",
                    "/sys/fs/cgroup/memory.swap.max",
                    capture_output=True,
                )
                hard_ram, hard_swap = map(int, limits.stdout.split())
                assert (hard_ram, hard_swap) == (memory * 1024**2, swap * 1024**2)
                page_size = int(docker("exec", name, "getconf", "PAGESIZE", capture_output=True).stdout)
                swap_peak = docker(
                    "exec",
                    name,
                    "cat",
                    "/sys/fs/cgroup/memory.swap.peak",
                    capture_output=True,
                )
                result["swap_peak_bytes"] = int(swap_peak.stdout)
                assert result["swap_peak_bytes"] <= swap * 1024**2
                docker("stop", "--time", "35", name, stdout=subprocess.DEVNULL)
                status = docker(
                    "inspect",
                    name,
                    "--format",
                    "{{.State.ExitCode}}",
                    capture_output=True,
                ).stdout.strip()
                # The kernel can temporarily charge a page above memory.max during reclaim.
                result["passed"] = status == "0" and result["peak_bytes"] <= hard_ram + 2 * page_size
                break
            time.sleep(2)
    except (
        AssertionError,
        OSError,
        subprocess.CalledProcessError,
        ValueError,
    ) as error:
        result["test_error"] = type(error).__name__
    finally:
        listener.shutdown()
        listener.server_close()
        state = subprocess.run(
            ["docker", "inspect", name, "--format", "{{.State.OOMKilled}}"],
            capture_output=True,
            text=True,
        )
        result["oom_killed"] = state.stdout.strip() == "true"
        result["passed"] &= not result["oom_killed"]
        if not result["passed"]:
            subprocess.run(["docker", "logs", "--tail", "35", name], check=False)
        subprocess.run(["docker", "rm", "-f", name], check=False, stdout=subprocess.DEVNULL)
    return result


def main():
    results = []
    with tempfile.TemporaryDirectory() as directory:
        fixtures = Path(directory)
        fixtures.chmod(0o755)
        dags = Path(__file__).resolve().parents[1] / "ops/shared_airflow/dags"
        for source in dags.glob("amaris*.py"):
            # Speed up scheduling without changing task code or the deployed cadence.
            (fixtures / source.name).write_text(re.sub(r'schedule="[^"]+"', 'schedule="* * * * *"', source.read_text()))
        for memory, swap in ((416, 128), (448, 128), (512, 0)):
            results.append(test_budget(memory, swap, fixtures))
            print("AIRFLOW_MEMORY", json.dumps(results[-1]), flush=True)
            Path("airflow-sidecar-memory.json").write_text(json.dumps(results, indent=2))
            if results[-1]["passed"]:
                break
    assert any(
        result["passed"] and result["limit_mib"] <= 448 for result in results
    ), "Airflow has not passed at a cap that leaves at least 128 MiB in the earlier higher-headroom host sample."


if __name__ == "__main__":
    main()
