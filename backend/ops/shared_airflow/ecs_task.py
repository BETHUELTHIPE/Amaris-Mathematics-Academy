"""Run Airflow for Amaris staging in its own ECS container, reachable on this server only.

The website's admin opens it through a relay that asks for a certificate, after checking the
visitor is a signed-in super admin. Nobody can change anything through that way in, so Airflow
shows its pages without asking for a second sign-in.
"""

import json
import os
import re
import signal
import ssl
import subprocess
import sys
import tempfile
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from urllib.parse import quote, urlencode
from urllib.request import urlopen

from run import AIRFLOW, airflow_environment, stop, verify_metadata_role

ROOT = Path(__file__).resolve().parent
CA = ROOT / "aws-rds-eu-north-1.pem"
BASE = "https://localhost:8443/airflow"
HEALTH = BASE + "/api/v2/monitor/health"
NAME = "amaris_airflow_staging"
SCHEMA = "amaris_airflow"
RELAY = Path("/run/amaris-airflow-relay")
LOGS = Path("/opt/airflow/logs")
CHECKS = "^amaris_(student|tutor)_.*_watch$"
KEEP_RUNS_DAYS = 14
KEEP_LOGS_DAYS = 3


def read_secrets():
    meta = json.loads(os.environ["AMARIS_AIRFLOW_METADATA"])
    runtime = json.loads(os.environ["AMARIS_AIRFLOW_RUNTIME"])
    if (meta["database"], meta["username"], meta["schema"]) != (NAME, NAME, SCHEMA):
        raise ValueError("Wrong metadata scope")
    host = meta["host"]
    if not re.fullmatch(r"[a-z0-9.-]+\.eu-north-1\.rds\.amazonaws\.com", host):
        raise ValueError("Wrong metadata host")
    if not isinstance(meta["password"], str) or len(meta["password"]) < 24:
        raise ValueError("Missing metadata credential")
    if not CA.is_file():
        raise ValueError("Missing Stockholm RDS CA bundle")
    query = urlencode({"sslmode": "verify-full", "sslrootcert": str(CA), "connect_timeout": "5"})
    url = f"postgresql://{NAME}:{quote(meta['password'], safe='')}@{host}:5432/{NAME}?{query}"
    for key in ("fernet_key", "jwt_secret", "api_secret"):
        if not isinstance(runtime.get(key), str) or len(runtime[key]) < 32:
            raise ValueError("Invalid Airflow runtime signing key")
    return {
        "SHARED_AIRFLOW_DATABASE_URL": url,
        "SHARED_AIRFLOW_SCHEMA": SCHEMA,
        "SHARED_AIRFLOW_FERNET_KEY": runtime["fernet_key"],
        "SHARED_AIRFLOW_JWT_SECRET": runtime["jwt_secret"],
        "SHARED_AIRFLOW_API_SECRET": runtime["api_secret"],
    }


def boot_environment(source, directory):
    env, _ = airflow_environment(source, directory)
    env["AIRFLOW__API__BASE_URL"] = BASE
    env["AIRFLOW__CORE__EXECUTION_API_SERVER_URL"] = BASE + "/execution/"
    env["AIRFLOW__CORE__DAGS_FOLDER"] = str(ROOT / "ecs-dags")
    # About 105 short steps start every quarter hour. Two at a time finish well before the next ones.
    env["AIRFLOW__CORE__PARALLELISM"] = "2"
    # Each step prints its counts at this level. Without it the log page of every step is empty.
    env["AIRFLOW__LOGGING__LOGGING_LEVEL"] = "INFO"
    # The relay already lets in signed-in super admins only, and only to look.
    env["AIRFLOW__FAB__AUTH_ROLE_PUBLIC"] = "Viewer"
    return env


def health():
    paths = list(Path("/tmp").glob("amaris-ecs-airflow-runtime-*/local-ca.pem"))
    if len(paths) != 1:
        return 1
    try:
        ctx = ssl.create_default_context(cafile=str(paths[0]))
        with urlopen(HEALTH, timeout=4, context=ctx) as response:
            summary = json.load(response)
        return int(
            any(summary.get(k, {}).get("status") != "healthy" for k in ("metadatabase", "scheduler", "dag_processor"))
        )
    except (OSError, ValueError):
        return 1


def share_certificate(directory, folder=RELAY):
    """Give the relay the certificate this start made. It must not trust one from an earlier start."""
    if not folder.is_dir():
        return
    data = (directory / "local-ca.pem").read_text()
    if "PRIVATE KEY" in data:
        raise ValueError("Only the public certificate may be shared")
    pending = folder / "local-ca.pem.pending"
    pending.write_text(data)
    pending.chmod(0o644)
    pending.replace(folder / "local-ca.pem")


def tidy(env, now, logs=LOGS):
    """Delete old step logs, and start removing old runs so Airflow's database stays small."""
    oldest = (now - timedelta(days=KEEP_LOGS_DAYS)).timestamp()
    for path in logs.rglob("*.log"):
        if path.is_file() and path.stat().st_mtime < oldest:
            path.unlink(missing_ok=True)
    before = (now - timedelta(days=KEEP_RUNS_DAYS)).isoformat()
    return subprocess.Popen(
        [AIRFLOW, "db", "clean", "--clean-before-timestamp", before, "--skip-archive", "--yes"],
        env=env,
        start_new_session=True,
        stdout=subprocess.DEVNULL,
    )


def supervise(env):
    processes = [
        subprocess.Popen([AIRFLOW, *args], env=env, start_new_session=True)
        for args in (
            ("api-server", "--host", "127.0.0.1", "--port", "8443", "--workers", "1"),
            ("scheduler",),
            ("dag-processor",),
            # No check needs it, but without it Airflow's home page shows a red warning.
            ("triggerer",),
        )
    ]
    ending = False

    def terminate(*_):
        nonlocal ending
        ending = True

    signal.signal(signal.SIGTERM, terminate)
    signal.signal(signal.SIGINT, terminate)
    helpers = []
    due = time.monotonic() + 600
    try:
        if os.environ.get("AMARIS_AIRFLOW_RUN_CHECKS") == "true":
            # New checks start paused. This starts the student and tutor ones, and no others.
            command = [AIRFLOW, "dags", "unpause", "--treat-dag-id-as-regex", "--yes", CHECKS]
            helpers.append(subprocess.Popen(command, env=env, start_new_session=True, stdout=subprocess.DEVNULL))
        while not ending:
            if any(p.poll() is not None for p in processes):
                print("AIRFLOW_RUNTIME_CHILD_EXITED", flush=True)
                return 1
            if time.monotonic() > due:
                due += 24 * 3600
                helpers = [p for p in helpers if p.poll() is None] + [tidy(env, datetime.now(UTC))]
            time.sleep(0.5)
    finally:
        stop([*helpers, *processes])
    return 0


def main(argv):
    if argv == ["health"]:
        return health()
    if argv and argv[0] not in ("migrate", "cli"):
        raise ValueError("Unsupported Airflow command")
    source = read_secrets()
    prefix = "amaris-ecs-airflow-runtime-" if not argv else "amaris-ecs-airflow-cli-"
    with tempfile.TemporaryDirectory(prefix=prefix) as directory:
        env = boot_environment(source, Path(directory))
        verify_metadata_role(source)
        if argv:
            args = ["db", "migrate"] if argv == ["migrate"] else argv[1:]
            return subprocess.call([AIRFLOW, *args], env=env)
        result = subprocess.call([AIRFLOW, "db", "check-migrations", "--migration-wait-timeout", "30"], env=env)
        if result:
            return result
        share_certificate(Path(directory))
        # The checks skip a round that was due before this moment and has no counts.
        env["AMARIS_AIRFLOW_STARTED_AT"] = datetime.now(UTC).isoformat()
        return supervise(env)


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except Exception as error:
        # Initialization errors can include connection URLs. Never emit credentials.
        print("AIRFLOW_RUNTIME_STARTUP_FAILED", type(error).__name__, flush=True)
        sys.exit(1)
