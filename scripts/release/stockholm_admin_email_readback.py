"""Run a bounded, disposable S3 acceptance task on existing Stockholm ECS hosts."""

import json
import os
import subprocess
import time
from urllib.parse import urlsplit
from pathlib import Path

ACCOUNT = "110156539003"
REGION = "eu-north-1"
CLUSTER = "amaris-ecs-staging"
WEB_SERVICE = "amaris-web-staging-stateless"
STACK = "amaris-staging-school-pilot-storage"
ROLE = f"arn:aws:iam::{ACCOUNT}:role/amaris-staging-school-pilot-runtime"
LEGACY_DIGEST = "sha256:e1ec48a5f1b7b9e25d05ff8452d1b575bc26bedb1eab5365d11f02ec4f4246f4"
DIGEST = "sha256:0344b81f2838ae43b00f8b8c974830c15c6ad83cfc231707ecb0091c653874c6"
IMAGE = f"{ACCOUNT}.dkr.ecr.{REGION}.amazonaws.com/amaris-staging-frontend@{DIGEST}"
FAMILY = "amaris-staging-admin-readonly-canary"
WORKER_SERVICE = "amaris-staging-school-upload-worker"
CONTAINER = "backend"

CHECK = r"""
import os, uuid
from io import BytesIO
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlsplit
from urllib.request import urlopen
from django.core.files.base import ContentFile
from openpyxl import Workbook
from school_portal.uploads import upload_storage
from school_portal.validation import xlsx_as_csv

assert not any(os.environ.get(key) for key in (
    "AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY", "AWS_PROFILE",
    "AWS_S3_ACCESS_KEY_ID", "AWS_S3_SECRET_ACCESS_KEY", "AWS_S3_SESSION_PROFILE",
))
storage = upload_storage()
assert storage.region_name == "eu-north-1" and storage.querystring_auth
stem = f"school-uploads/schools/CANARY/{uuid.uuid4()}"
workbook = Workbook()
workbook.active.append(["first_name", "last_name", "date_of_birth", "grade",
                        "learner_email", "learner_cell", "parent_name",
                        "parent_email", "parent_cell"])
workbook.active.append(["Synthetic", "Staging", "2000-01-02", "Grade 12",
                        "nobody@example.test", "", "", "", ""])
buffer = BytesIO()
workbook.save(buffer)
xlsx = buffer.getvalue()
csv = xlsx_as_csv(xlsx)
assert b"nobody@example.test" in csv
for name, data in (("original.xlsx", xlsx), ("converted.csv", csv), ("original.csv", csv)):
    key = f"{stem}/{name}"
    assert storage.save(key, ContentFile(data)) == key
    metadata = storage.connection.meta.client.head_object(Bucket=storage.bucket_name, Key=key)
    assert metadata["ServerSideEncryption"] == "aws:kms"
    assert metadata["SSEKMSKeyId"] == os.environ["SCHOOLS_UPLOAD_KMS_KEY"]
    with storage.open(key, "rb") as file:
        assert file.read() == data
    presigned = storage.url(key)
    assert parse_qs(urlsplit(presigned).query)["X-Amz-Expires"] == ["300"]
    with urlopen(presigned, timeout=8) as response:
        assert response.status == 200 and response.read() == data
    try:
        urlopen(presigned.split("?", 1)[0], timeout=8).close()
    except HTTPError as exc:
        assert exc.code == 403
    else:
        raise AssertionError("Unsigned file was accessible")
print("STOCKHOLM_CSV_AND_XLSX_STORAGE_VERIFIED", flush=True)
"""


BROKER_CHECK = r"""
import base64
import os
import socket
import ssl
import tempfile
import threading
import uuid
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit
from celery import Celery
from celery.contrib.testing.worker import start_worker
from redis import Redis

phase = "configuration"
try:
    broker = urlsplit(os.environ["AMARIS_SHARED_CELERY_BROKER_URL"])
    assert broker.scheme == "rediss" and broker.path == "/14" and broker.hostname and broker.password
    certificate = os.environ["AMARIS_SHARED_VALKEY_CA"].strip()
    if not certificate.startswith("-----BEGIN CERTIFICATE-----"):
        certificate = base64.b64decode(certificate, validate=True).decode("ascii")
    assert certificate.startswith("-----BEGIN CERTIFICATE-----")
    queue = "school_uploads_canary_" + uuid.uuid4().hex
    seen = threading.Event()

    with tempfile.TemporaryDirectory(prefix="school-valkey-") as directory:
        path = Path(directory) / "ca.pem"
        path.write_text(certificate)
        path.chmod(0o600)
        phase = "tcp"
        context = ssl.create_default_context(cafile=str(path))
        with socket.create_connection((broker.hostname, broker.port or 6379), timeout=6) as tcp:
            phase = "tls"
            with context.wrap_socket(tcp, server_hostname=broker.hostname):
                pass
        params = dict(parse_qsl(broker.query))
        params.update(ssl_ca_certs=str(path), ssl_cert_reqs="required")
        address = urlunsplit(broker._replace(query=urlencode(params)))
        phase = "redis_auth"
        with Redis.from_url(address, socket_connect_timeout=6, socket_timeout=6, ssl_check_hostname=True) as client:
            assert client.ping()
        phase = "kombu_connection"
        # This is a dedicated probe, not the application singleton. Its connection
        # must be assigned before Celery builds producer or worker pools.
        for key in ("CELERY_BROKER_URL", "CELERY_BROKER_READ_URL", "CELERY_BROKER_WRITE_URL", "CELERY_RESULT_BACKEND"):
            os.environ.pop(key, None)
        probe = Celery("school_broker_probe", broker=address, set_as_current=False, fixups=[])
        probe.conf.update(
            broker_read_url=address,
            broker_write_url=address,
            result_backend=None,
            broker_connection_timeout=6,
            broker_connection_retry_on_startup=False,
            broker_connection_retry=False,
            broker_transport_options={"socket_connect_timeout": 6, "socket_timeout": 6},
            broker_use_ssl={"ssl_cert_reqs": ssl.CERT_REQUIRED, "ssl_ca_certs": str(path), "ssl_check_hostname": True},
            worker_enable_remote_control=False,
            worker_send_task_events=False,
            task_send_sent_event=False,
            task_default_queue=queue,
        )
        with probe.connection_for_read() as connection:
            connection.ensure_connection(max_retries=0)
        with probe.connection_for_write() as connection:
            connection.ensure_connection(max_retries=0)

        @probe.task(name="school_pilot_canary.queue_check", ignore_result=True, queue=queue, shared=False)
        def received(token):
            if token == queue:
                seen.set()

        phase = "celery_start"
        with start_worker(probe, perform_ping_check=False, pool="solo", queues=[queue], loglevel="ERROR", shutdown_timeout=12):
            phase = "celery_publish"
            received.apply_async(args=[queue], queue=queue, retry=False, expires=20)
            phase = "celery_receive"
            assert seen.wait(20), "canary message not delivered"
        probe.close()
except Exception as exc:
    # Do not emit a connection exception that could contain a broker URL.
    types = [type(exc).__name__]
    if exc.__cause__ is not None:
        types.append(type(exc.__cause__).__name__)
    print("STOCKHOLM_SCHOOL_WORKER_FAILED_" + phase + "_" + "_".join(types), flush=True)
    raise SystemExit(7) from None
print("STOCKHOLM_SCHOOL_WORKER_BROKER_VERIFIED", flush=True)
"""


DB_CHECK = r'''
import base64
import io
import json
import os
import tempfile
from urllib.parse import unquote, urlsplit

import psycopg
from dotenv import dotenv_values

def config(text):
    if text.lstrip().startswith("{"):
        return json.loads(text)
    return dotenv_values(stream=io.StringIO(text), interpolate=False)

phase = "bundle"
try:
    bundle = os.environ["AMARIS_RUNTIME_ENV"]
    values = config(bundle)
    if not values.get("DATABASE_URL"):
        values = config(base64.b64decode(bundle, validate=True).decode())
    dsn = values["DATABASE_URL"]
    phase = "staging_identity"
    p = urlsplit(dsn)
    ref = "atyhhjwwxgzeurnwayay"
    assert p.scheme in {"postgres", "postgresql"} and p.password
    assert p.port in {None, 5432, 6543} and p.path in {"/postgres", "/postgres/"}
    assert p.hostname == f"db.{ref}.supabase.co" or (
        (p.hostname or "").endswith(".pooler.supabase.com")
        and unquote(p.username or "").endswith(f".{ref}")
    )
    phase = "verified_tls"
    # Supabase Root 2021 CA. Do not downgrade hostname/certificate validation.
    provider_ca = "-----BEGIN CERTIFICATE-----\nMIIDxDCCAqygAwIBAgIUbLxMod62P2ktCiAkxnKJwtE9VPYwDQYJKoZIhvcNAQEL\nBQAwazELMAkGA1UEBhMCVVMxEDAOBgNVBAgMB0RlbHdhcmUxEzARBgNVBAcMCk5l\ndyBDYXN0bGUxFTATBgNVBAoMDFN1cGFiYXNlIEluYzEeMBwGA1UEAwwVU3VwYWJh\nc2UgUm9vdCAyMDIxIENBMB4XDTIxMDQyODEwNTY1M1oXDTMxMDQyNjEwNTY1M1ow\nazELMAkGA1UEBhMCVVMxEDAOBgNVBAgMB0RlbHdhcmUxEzARBgNVBAcMCk5ldyBD\nYXN0bGUxFTATBgNVBAoMDFN1cGFiYXNlIEluYzEeMBwGA1UEAwwVU3VwYWJhc2Ug\nUm9vdCAyMDIxIENBMIIBIjANBgkqhkiG9w0BAQEFAAOCAQ8AMIIBCgKCAQEAqQXW\nQyHOB+qR2GJobCq/CBmQ40G0oDmCC3mzVnn8sv4XNeWtE5XcEL0uVih7Jo4Dkx1Q\nDmGHBH1zDfgs2qXiLb6xpw/CKQPypZW1JssOTMIfQppNQ87K75Ya0p25Y3ePS2t2\nGtvHxNjUV6kjOZjEn2yWEcBdpOVCUYBVFBNMB4YBHkNRDa/+S4uywAoaTWnCJLUi\ncvTlHmMw6xSQQn1UfRQHk50DMCEJ7Cy1RxrZJrkXXRP3LqQL2ijJ6F4yMfh+Gyb4\nO4XajoVj/+R4GwywKYrrS8PrSNtwxr5StlQO8zIQUSMiq26wM8mgELFlS/32Uclt\nNaQ1xBRizkzpZct9DwIDAQABo2AwXjALBgNVHQ8EBAMCAQYwHQYDVR0OBBYEFKjX\nuXY32CztkhImng4yJNUtaUYsMB8GA1UdIwQYMBaAFKjXuXY32CztkhImng4yJNUt\naUYsMA8GA1UdEwEB/wQFMAMBAf8wDQYJKoZIhvcNAQELBQADggEBAB8spzNn+4VU\ntVxbdMaX+39Z50sc7uATmus16jmmHjhIHz+l/9GlJ5KqAMOx26mPZgfzG7oneL2b\nVW+WgYUkTT3XEPFWnTp2RJwQao8/tYPXWEJDc0WVQHrpmnWOFKU/d3MqBgBm5y+6\njB81TU/RG2rVerPDWP+1MMcNNy0491CTL5XQZ7JfDJJ9CCmXSdtTl4uUQnSuv/Qx\nCea13BX2ZgJc7Au30vihLhub52De4P/4gonKsNHYdbWjg7OWKwNv/zitGDVDB9Y2\nCMTyZKG3XEu5Ghl1LEnI3QmEKsqaCLv12BnVjbkSeZsMnevJPs1Ye6TjjJwdik5P\no/bKiIz+Fq8=\n-----END CERTIFICATE-----\n"
    import hashlib
    assert hashlib.sha256(provider_ca.encode()).hexdigest() == "700723581420dd1ac98fd7e9ac529f0ef210eadcaf87fc868a3ad7d114c2f3b7"
    with tempfile.NamedTemporaryFile(mode="w", suffix=".pem") as ca:
        ca.write(provider_ca)
        ca.flush()
        with psycopg.connect(
            host=p.hostname, port=p.port or 5432, dbname=p.path.strip("/"),
            user=unquote(p.username), password=unquote(p.password), sslmode="verify-full",
            sslrootcert=ca.name, connect_timeout=8,
        ) as conn:
            phase = "readonly_schema"
            with conn.cursor() as cursor:
                cursor.execute("SET TRANSACTION READ ONLY")
                cursor.execute("SET LOCAL statement_timeout = 4000")
                cursor.execute("""
                    SELECT COUNT(*),
                           COUNT(*) FILTER (WHERE is_active AND is_staff AND is_superuser),
                           COUNT(*) FILTER (WHERE is_active AND is_staff AND is_superuser
                                            AND password <> '' AND left(password, 1) <> '!')
                    FROM auth_user
                    WHERE encode(sha256(convert_to(lower(trim(email)), 'UTF8')), 'hex') = %s
                """, ("dff017c2f812483ad01fbb1988d70e420ffd574b53b88c51a1c97d6a4f314d8d",))
                matches, enabled, usable = cursor.fetchone()
                cursor.execute("SELECT to_regclass('public.otp_totp_totpdevice') IS NOT NULL")
                totp_table = cursor.fetchone()[0]
                mfa = None
                if totp_table:
                    cursor.execute("""
                        SELECT COUNT(*) FROM auth_user u
                        WHERE encode(sha256(convert_to(lower(trim(u.email)), 'UTF8')), 'hex') = %s
                        AND u.is_active AND u.is_staff AND u.is_superuser
                        AND EXISTS (SELECT 1 FROM otp_totp_totpdevice d WHERE d.confirmed AND d.user_id = u.id)
                    """, ("dff017c2f812483ad01fbb1988d70e420ffd574b53b88c51a1c97d6a4f314d8d",))
                    mfa = cursor.fetchone()[0]
                print(
                    f"STAGING_ADMIN_READBACK_COUNTS matching_accounts={matches} "
                    f"active_superusers={enabled} superusers_with_password={usable} confirmed_totp={mfa}",
                    flush=True,
                )
except Exception as exc:
    detail = str(exc).casefold()
    families = {
        "certificate": ("certificate verify", "root certificate", "does not match host"),
        "auth": ("password authentication failed", "tenant or user not found"),
        "timeout": ("timeout expired", "connection timed out"),
        "pooler": ("unsupported startup parameter", "max clients"),
        "dns": ("could not translate host", "name or service not known"),
    }
    reason = next((name for name, terms in families.items() if any(term in detail for term in terms)), "unclassified")
    print("SCHOOL_DB_PREFLIGHT_FAILED_" + phase + "_" + type(exc).__name__ + "_" + reason, flush=True)
    raise SystemExit(7) from None
print("SCHOOL_STAGING_DATABASE_TLS_AND_READONLY_VERIFIED", flush=True)
'''


def aws(*args, payload=None):
    command = ["aws", "--region", REGION, "--no-cli-pager", *args, "--output", "json"]
    if payload is not None:
        command.extend(["--cli-input-json", json.dumps(payload)])
    return json.loads(subprocess.check_output(command, text=True))


def start_worker_service(revision, network, log_group, log_prefix):
    initial = aws("ecs", "describe-services", "--cluster", CLUSTER, "--services", WORKER_SERVICE)
    changed = False
    if initial.get("services"):
        prior = initial["services"][0]
        assert prior["serviceName"] == WORKER_SERVICE and "/amaris-staging-school-upload-worker:" in prior["taskDefinition"]
        deployed = aws("ecs", "describe-task-definition", "--task-definition", prior["taskDefinition"])["taskDefinition"]
        assert deployed["taskRoleArn"] == ROLE and deployed["containerDefinitions"][0]["image"] == IMAGE
        assert prior["desiredCount"] in {0, 1}
        if prior["desiredCount"] == 0:
            assert prior["runningCount"] == 0 and prior["pendingCount"] == 0
            service = aws("ecs", "update-service", "--cluster", CLUSTER, "--service", WORKER_SERVICE,
                          "--task-definition", revision, "--desired-count", "1")["service"]
            changed = True
        else:
            # Do not replace a service already started by the preceding authorized deployment.
            service = prior
            revision = prior["taskDefinition"]
    else:
        assert initial.get("failures") and all(f.get("reason") == "MISSING" for f in initial["failures"])
        service = aws("ecs", "create-service", payload={
            "cluster": CLUSTER, "serviceName": WORKER_SERVICE, "taskDefinition": revision,
            "desiredCount": 1, "launchType": "EC2",
            "deploymentConfiguration": {
                "minimumHealthyPercent": 0, "maximumPercent": 100,
                "deploymentCircuitBreaker": {"enable": True, "rollback": True},
            },
            "networkConfiguration": {"awsvpcConfiguration": {
                "subnets": network["subnets"], "securityGroups": network["securityGroups"], "assignPublicIp": "DISABLED",
            }},
            "enableExecuteCommand": False,
            "tags": [{"key":"Environment","value":"staging"}, {"key":"Feature","value":"school-pilot"}],
        })["service"]
        changed = True
    if service["taskDefinition"] != revision:
        raise SystemExit("Unexpected service task definition")
    verified = False
    try:
        for attempt in range(24):
            active = aws("ecs", "describe-services", "--cluster", CLUSTER, "--services", WORKER_SERVICE)["services"][0]
            if active["taskDefinition"] != revision:
                raise RuntimeError("Worker revision changed")
            if active["runningCount"] == 1 and active["pendingCount"] == 0:
                tasks = aws("ecs", "list-tasks", "--cluster", CLUSTER, "--service-name", WORKER_SERVICE)["taskArns"]
                for task in tasks:
                    stream = f"{log_prefix}/{CONTAINER}/{task.rsplit('/', 1)[-1]}"
                    try:
                        logs = aws("logs", "get-log-events", "--log-group-name", log_group, "--log-stream-name", stream)
                    except subprocess.CalledProcessError:
                        continue
                    if any(e["message"].strip().endswith("STOCKHOLM_SCHOOL_PERSISTENT_WORKER_READY") for e in logs["events"]):
                        time.sleep(12)
                        state = aws("ecs", "describe-tasks", "--cluster", CLUSTER, "--tasks", task)["tasks"][0]
                        if state["lastStatus"] == "RUNNING" and state["taskDefinitionArn"] == revision:
                            print("STOCKHOLM_ONE_PERSISTENT_SCHOOL_WORKER_RUNNING", flush=True)
                            verified = True
                            return
            if any(d.get("rolloutState") == "FAILED" for d in active.get("deployments", [])):
                break
            time.sleep(7)
        print("SCHOOL_WORKER_NOT_STABLE", flush=True)
        tasks = aws("ecs", "list-tasks", "--cluster", CLUSTER, "--service-name", WORKER_SERVICE, "--desired-status", "STOPPED").get("taskArns", [])
        for task in tasks[:3]:
            stream = f"{log_prefix}/{CONTAINER}/{task.rsplit('/', 1)[-1]}"
            try:
                logs = aws("logs", "get-log-events", "--log-group-name", log_group, "--log-stream-name", stream)
            except subprocess.CalledProcessError:
                continue
            for event in logs["events"]:
                if event["message"].startswith("SCHOOL_RUNTIME_FAILED_"):
                    print(event["message"], flush=True)
        raise SystemExit("School worker did not stay ready")
    finally:
        if not verified and changed:
            # Only undo this run's new school service desired count, never an existing service.
            current = aws("ecs", "describe-services", "--cluster", CLUSTER, "--services", WORKER_SERVICE)["services"][0]
            if current["serviceArn"] == service["serviceArn"] and current["taskDefinition"] == revision:
                aws("ecs", "update-service", "--cluster", CLUSTER, "--service", WORKER_SERVICE, "--desired-count", "0")
                print("NEW_SCHOOL_WORKER_SCALED_TO_ZERO", flush=True)


def main():
    if aws("sts", "get-caller-identity")["Account"] != ACCOUNT:
        raise SystemExit("Wrong account")
    if os.environ.get("AWS_REGION") != REGION:
        raise SystemExit("Wrong region")
    stack = aws("cloudformation", "describe-stacks", "--stack-name", STACK)["Stacks"][0]
    assert stack["StackStatus"] == "CREATE_COMPLETE"
    values = {entry["OutputKey"]: entry["OutputValue"] for entry in stack["Outputs"]}
    assert values["RuntimeRoleArn"] == ROLE
    assert values["BucketName"] == f"amaris-staging-school-uploads-{ACCOUNT}-{REGION}"
    assert values["KeyArn"].startswith(f"arn:aws:kms:{REGION}:{ACCOUNT}:key/")
    service = aws("ecs", "describe-services", "--cluster", CLUSTER, "--services", WEB_SERVICE)["services"][0]
    assert service["status"] == "ACTIVE" and service["pendingCount"] == 0 and service["runningCount"] >= 2
    network = service["networkConfiguration"]["awsvpcConfiguration"]
    assert network["subnets"] and network["securityGroups"]
    assert network.get("assignPublicIp", "DISABLED") == "DISABLED"
    base = aws("ecs", "describe-task-definition", "--task-definition", service["taskDefinition"])["taskDefinition"]
    execution_role = base["executionRoleArn"]
    assert execution_role.startswith(f"arn:aws:iam::{ACCOUNT}:role/")
    backend = next(c for c in base["containerDefinitions"] if c["name"] == "backend")
    logging = backend["logConfiguration"]
    assert logging["logDriver"] == "awslogs"
    assert logging["options"]["awslogs-region"] == REGION
    log_group = logging["options"]["awslogs-group"]
    assert "staging" in log_group and "production" not in log_group
    log_prefix = logging["options"]["awslogs-stream-prefix"]
    assert log_prefix and "/" not in log_prefix
    mode = os.getenv("SCHOOL_CANARY_MODE")
    broker_mode = mode == "broker"
    db_mode = mode == "db"
    migrate_mode = mode == "migrate"
    worker_mode = mode == "worker"
    smoke_mode = mode == "smoke"
    marker = "STOCKHOLM_SCHOOL_WORKER_BROKER_VERIFIED" if broker_mode else "STOCKHOLM_CSV_AND_XLSX_STORAGE_VERIFIED"
    if db_mode:
        marker = "SCHOOL_STAGING_DATABASE_TLS_AND_READONLY_VERIFIED"
    if DIGEST != LEGACY_DIGEST:
        import re
        assert re.fullmatch(r"sha256:[0-9a-f]{64}", DIGEST)
        assert db_mode
        assert service["taskDefinition"].endswith("/amaris-staging-admin-native-monitoring-full-candidate:8")
    if migrate_mode:
        marker = "SCHOOL_STAGING_MIGRATIONS_APPLIED"
    if smoke_mode:
        marker = "SCHOOL_REAL_WORKER_XLSX_UPLOAD_VERIFIED"
        active = aws("ecs", "describe-services", "--cluster", CLUSTER, "--services", WORKER_SERVICE)["services"][0]
        assert active["status"] == "ACTIVE" and active["runningCount"] == active["desiredCount"] == 1 and not active["pendingCount"]
        worker_def = aws("ecs", "describe-task-definition", "--task-definition", active["taskDefinition"])["taskDefinition"]
        assert worker_def["taskRoleArn"] == ROLE
        assert worker_def["containerDefinitions"][0]["image"] == IMAGE.replace(DIGEST, LEGACY_DIGEST)
    injected = []
    assert db_mode
    if broker_mode or db_mode or migrate_mode or worker_mode or smoke_mode:
        wanted = {"AMARIS_RUNTIME_ENV"} if (db_mode or migrate_mode) else {"AMARIS_SHARED_CELERY_BROKER_URL", "AMARIS_SHARED_VALKEY_CA"}
        if worker_mode or smoke_mode:
            wanted = {"AMARIS_RUNTIME_ENV", "AMARIS_SHARED_CELERY_BROKER_URL", "AMARIS_SHARED_VALKEY_CA"}
        injected = [s for s in backend.get("secrets", []) if s["name"] in wanted]
        assert {s["name"] for s in injected} == wanted
        assert all(
            s["valueFrom"].startswith((f"arn:aws:ssm:{REGION}:{ACCOUNT}:parameter/", f"arn:aws:secretsmanager:{REGION}:{ACCOUNT}:secret:"))
            and "staging" in s["valueFrom"].lower()
            and "production" not in s["valueFrom"].lower()
            for s in injected
        ), "Only explicitly staged references may be injected"
    command = ["manage.py", "shell", "-c", DB_CHECK if db_mode else BROKER_CHECK if broker_mode else CHECK]
    if migrate_mode or worker_mode or smoke_mode:
        script = Path(__file__).with_name("school_stockholm_release_runtime.py").read_text(encoding="utf-8")
        compile(script, "<school-stockholm-runtime>", "exec")
        command = ["-c", script, mode]
    origin = ""
    if worker_mode or smoke_mode:
        stage_env = {p["name"]: p["value"] for p in backend.get("environment", [])}
        candidates = stage_env.get("AMARIS_STAGING_WEB_CSRF_ORIGINS", "").replace(" ", ",").split(",")
        eligible = [item.strip() for item in candidates if urlsplit(item.strip()).scheme == "https" and urlsplit(item.strip()).hostname and "*" not in item]
        assert eligible, "No verified HTTPS origin configured on the active Stockholm staging web task"
        origin = eligible[0].rstrip("/")
    revision = aws("ecs", "register-task-definition", payload={
        "family": WORKER_SERVICE if worker_mode else FAMILY,
        "taskRoleArn": ROLE,
        "executionRoleArn": execution_role,
        "networkMode": "awsvpc",
        "requiresCompatibilities": ["EC2"],
        "runtimePlatform": {"cpuArchitecture": "ARM64", "operatingSystemFamily": "LINUX"},
        "containerDefinitions": [{
            "name": CONTAINER,
            "image": IMAGE,
            "cpu": 128,
            "memory": 768,
            "essential": True,
            "entryPoint": ["python"],
            "command": command,
            "secrets": injected,
            "environment": [
                {"name": name, "value": value} for name, value in {
                    "DJANGO_DEBUG": "true",
                    "DJANGO_SECRET_KEY": "only-a-disposable-synthetic-canary",
                    "DATABASE_URL": "sqlite:////tmp/amaris-school-probe.sqlite3",
                    "SUPABASE_DATABASE_REQUIRED": "false",
                    "SCHOOLS_PORTAL_ENABLED": "false",
                    "SCHOOLS_DEPLOYMENT_ENV": "staging",
                    "SCHOOLS_PORTAL_ORIGIN": origin,
                    "SCHOOLS_REQUIRE_EMPTY_QUEUE": "1",
                    "SCHOOLS_UPLOAD_BUCKET": values["BucketName"],
                    "SCHOOLS_UPLOAD_KMS_KEY": values["KeyArn"],
                    "AWS_REGION": REGION,
                    "AWS_DEFAULT_REGION": REGION,
                }.items()
            ],
            "logConfiguration": {"logDriver": "awslogs", "options": {
                "awslogs-region": REGION,
                "awslogs-group": log_group,
                "awslogs-stream-prefix": log_prefix,
                "mode": "blocking",
            }},
        }],
        "tags": [{"key": "Environment", "value": "staging"}, {"key": "Feature", "value": "school-pilot"}],
    })["taskDefinition"]["taskDefinitionArn"]
    if worker_mode:
        start_worker_service(revision, network, log_group, log_prefix)
        return
    result = aws("ecs", "run-task", payload={
        "cluster": CLUSTER,
        "taskDefinition": revision,
        "count": 1,
        "launchType": "EC2",
        "networkConfiguration": {"awsvpcConfiguration": {
            "subnets": network["subnets"],
            "securityGroups": network["securityGroups"],
            "assignPublicIp": "DISABLED",
        }},
        "startedBy": FAMILY,
        "clientToken": f"school-s3-{mode}-{os.environ['GITHUB_RUN_ID']}-{os.environ['GITHUB_RUN_ATTEMPT']}",
    })
    if result.get("failures") or len(result.get("tasks", [])) != 1:
        raise SystemExit("ECS placement failed: " + str([f.get("reason") for f in result.get("failures", [])]))
    task = result["tasks"][0]["taskArn"]
    print("CANARY_TASK_ID=" + task.rsplit("/", 1)[-1], flush=True)
    for _ in range(35):
        current = aws("ecs", "describe-tasks", "--cluster", CLUSTER, "--tasks", task)["tasks"][0]
        if current["lastStatus"] == "STOPPED":
            container = next(c for c in current["containers"] if c["name"] == CONTAINER)
            if container.get("exitCode") != 0:
                # Startup/runtime messages may contain temporary URLs; output only statuses and reason codes.
                reason = " ".join(filter(None, (current.get("stoppedReason"), container.get("reason"))))
                classifier = next((label for label in ("AccessDenied", "ResourceInitializationError", "CannotPullContainerError", "CannotStartContainerError") if label in reason), "other")
                print(json.dumps({"stopCode": current.get("stopCode"), "exitCode": container.get("exitCode"), "classifier": classifier}))
                if (broker_mode or db_mode or migrate_mode or smoke_mode) and container.get("exitCode") == 7:
                    stream = f"{log_prefix}/{CONTAINER}/{task.rsplit('/', 1)[-1]}"
                    for _ in range(4):
                        try:
                            log = aws("logs", "get-log-events", "--log-group-name", log_group, "--log-stream-name", stream)
                        except subprocess.CalledProcessError:
                            time.sleep(4)
                            continue
                        notices = [e["message"] for e in log["events"] if e["message"].startswith(("STOCKHOLM_SCHOOL_WORKER_FAILED_", "SCHOOL_DB_PREFLIGHT_FAILED_", "SCHOOL_RUNTIME_FAILED_"))]
                        if notices:
                            if smoke_mode:
                                for event in log["events"]:
                                    message = event["message"]
                                    if message.startswith("SCHOOL_SMOKE_STEP_") or message in {
                                        "SCHOOL_SYNTHETIC_DATABASE_RECORDS_REMOVED", "SCHOOL_SYNTHETIC_JOB_STILL_PENDING_NOT_DELETED",
                                    }:
                                        print(message)
                            for notice in notices:
                                print(notice)
                            break
                        time.sleep(4)
                raise SystemExit("School acceptance task did not pass")
            log_stream = f"{log_prefix}/{CONTAINER}/{task.rsplit('/', 1)[-1]}"
            for _ in range(5):
                try:
                    log = aws("logs", "get-log-events", "--log-group-name", log_group, "--log-stream-name", log_stream)
                except subprocess.CalledProcessError:
                    time.sleep(5)
                    continue
                if any(e["message"] == marker for e in log["events"]):
                    print(marker)
                    if smoke_mode:
                        assert any(e["message"] == "SCHOOL_STOCKHOLM_REGISTRATION_PRIVATELY_VERIFIED" for e in log["events"])
                        print("SCHOOL_STOCKHOLM_REGISTRATION_PRIVATELY_VERIFIED")
                        assert any(e["message"] == "SCHOOL_SYNTHETIC_DATABASE_RECORDS_REMOVED" for e in log["events"])
                        print("SCHOOL_SYNTHETIC_DATABASE_RECORDS_REMOVED")
                    if db_mode:
                        for event in log["events"]:
                            if event["message"].startswith("STAGING_ADMIN_READBACK_"):
                                print(event["message"])
                    return
                time.sleep(5)
            raise SystemExit("Canary exited successfully; verification marker could not be read")
        time.sleep(8)
    aws("ecs", "stop-task", "--cluster", CLUSTER, "--task", task, "--reason", "School S3 canary exceeded time limit")
    raise SystemExit("School canary timed out; stopped this task only")


if __name__ == "__main__":
    main()
