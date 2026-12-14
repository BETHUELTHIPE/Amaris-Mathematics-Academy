"""Load the exact cached staging backend into the GitHub Actions Docker runner."""

import json
import os
import re
import secrets
import shlex
import subprocess
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

import boto3
from botocore.exceptions import ClientError


ACCOUNT = "110156539003"
REGION = "eu-north-1"
CLUSTER = "amaris-ecs-staging"
SERVICE = "amaris-web-staging-stateless"
REVISION = "amaris-staging-admin-native-monitoring-full-candidate:8"
IMAGE = (
    f"{ACCOUNT}.dkr.ecr.{REGION}.amazonaws.com/amaris-staging-frontend"
    "@sha256:520f374e326f0a436258d8b2ce408966310490aad36a9f9bb65da8589726b1cd"
)
RECOVERED_TAG = "amaris-library-backend-base:recovered"
LOCAL_PORT = 34679
MAX_BYTES = 2 * 1024**3
IMAGE_ID = re.compile(r"sha256:[a-f0-9]{64}")


def find_running_backend():
    identity = boto3.client("sts", region_name=REGION).get_caller_identity()
    if identity["Account"] != ACCOUNT:
        raise RuntimeError("Unexpected staging AWS account")
    ecs = boto3.client("ecs", region_name=REGION)
    service, = ecs.describe_services(cluster=CLUSTER, services=[SERVICE])["services"]
    definition = service["taskDefinition"]
    if definition.rsplit("/", 1)[-1] != REVISION or service["runningCount"] != 2:
        raise RuntimeError("The verified staging baseline or running count has changed")
    task_arns = ecs.list_tasks(cluster=CLUSTER, serviceName=SERVICE, desiredStatus="RUNNING")["taskArns"]
    tasks = ecs.describe_tasks(cluster=CLUSTER, tasks=task_arns)["tasks"]
    if len(tasks) != 2 or any(task["taskDefinitionArn"] != definition for task in tasks):
        raise RuntimeError("The two running web replicas must share the pinned definition")
    task = sorted(tasks, key=lambda row: row["containerInstanceArn"])[0]
    backend, = [container for container in task["containers"] if container["name"] == "backend"]
    container_id = backend["runtimeId"]
    if backend["image"] != IMAGE or not re.fullmatch(r"[a-f0-9]{64}", container_id):
        raise RuntimeError("The running backend image does not match the pinned baseline")
    host, = ecs.describe_container_instances(
        cluster=CLUSTER, containerInstances=[task["containerInstanceArn"]]
    )["containerInstances"]
    if not host["agentConnected"]:
        raise RuntimeError("The staging ECS agent is disconnected")
    return host["ec2InstanceId"], container_id


HOST_SERVER = '''
from http.server import BaseHTTPRequestHandler, HTTPServer
import gzip
import shutil
import subprocess

archive_path, image, container, port = PARAMETERS
cached = subprocess.check_output(["docker", "image", "inspect", "--format", "{{.Id}}", image], text=True).strip()
active = subprocess.check_output(["docker", "inspect", "--format", "{{.Image}}", container], text=True).strip()
if cached != active:
    raise SystemExit("Cached image does not match the running image")

class Export(BaseHTTPRequestHandler):
    def log_message(self, *_args):
        pass

    def do_GET(self):
        if self.path == "/ready":
            self.send_response(200)
            self.send_header("X-Image-Id", cached)
            self.end_headers()
            return
        if self.path != archive_path:
            self.send_error(404)
            return
        self.send_response(200)
        self.send_header("Content-Type", "application/gzip")
        self.send_header("X-Image-Id", cached)
        self.end_headers()
        with subprocess.Popen(["nice", "-n", "15", "docker", "image", "save", image],
                              stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as export:
            try:
                with gzip.GzipFile(fileobj=self.wfile, mode="wb", compresslevel=1) as compressed:
                    shutil.copyfileobj(export.stdout, compressed, 128 * 1024)
            except (BrokenPipeError, ConnectionResetError):
                export.terminate()
                return
            if export.wait() != 0:
                raise RuntimeError("Docker did not complete the cached image export")
        self.server.exported = True

with HTTPServer(("127.0.0.1", port), Export) as server:
    server.exported = False
    while not server.exported:
        server.handle_request()
'''


def fetch_archive(instance_id, container_id, archive_path):
    remote_port = 35000 + secrets.randbelow(20000)
    path = "/" + secrets.token_hex(16)
    source = f"PARAMETERS = {(path, IMAGE, container_id, remote_port)!r}\n" + HOST_SERVER
    command = "nice -n 15 timeout --kill-after=2 780 python3 -c " + shlex.quote(source)
    ssm = boto3.client("ssm", region_name=REGION)
    request = ssm.send_command(
        InstanceIds=[instance_id],
        DocumentName="AWS-RunShellScript",
        Comment="Export the cached Amaris staging backend over an authenticated loopback tunnel",
        TimeoutSeconds=45,
        Parameters={"commands": [command], "executionTimeout": ["790"]},
    )
    command_id = request["Command"]["CommandId"]
    try:
        with tempfile.TemporaryFile() as session_log, subprocess.Popen(
            [
                "aws", "ssm", "start-session", "--region", REGION, "--target", instance_id,
                "--document-name", "AWS-StartPortForwardingSession",
                "--parameters", json.dumps({
                    "portNumber": [str(remote_port)], "localPortNumber": [str(LOCAL_PORT)],
                }),
            ],
            stdin=subprocess.PIPE,
            stdout=session_log,
            stderr=session_log,
        ) as session:
            try:
                return stream_archive(session, session_log, path, archive_path)
            finally:
                if session.poll() is None:
                    session.terminate()
                    try:
                        session.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        session.kill()
    finally:
        try:
            ssm.cancel_command(CommandId=command_id, InstanceIds=[instance_id])
        except ClientError as error:
            if error.response["Error"]["Code"] not in {"InvalidCommandId", "InvalidInstanceId"}:
                print("The loopback exporter will exit under its execution timeout")


def stream_archive(session, session_log, path, archive_path):
    origin = f"http://127.0.0.1:{LOCAL_PORT}"
    for _ in range(24):
        if session.poll() is not None:
            session_log.seek(0)
            output = session_log.read().decode(errors="replace")
            aws_error = re.search(r"An error occurred \(([A-Za-z0-9_]+)\)", output)
            raise RuntimeError(f"SSM port forwarding failed: {aws_error[1] if aws_error else 'session closed'}")
        try:
            with urllib.request.urlopen(origin + "/ready", timeout=2) as response:
                image_id = response.headers.get("X-Image-Id", "")
                if IMAGE_ID.fullmatch(image_id):
                    break
        except (urllib.error.URLError, TimeoutError, ConnectionError):
            pass
        time.sleep(1)
    else:
        raise RuntimeError("The authenticated loopback export did not become ready")
    with urllib.request.urlopen(origin + path, timeout=120) as response, archive_path.open("wb") as output:
        if response.headers.get("X-Image-Id") != image_id:
            raise RuntimeError("Cache identity changed before the image transfer")
        total = 0
        while chunk := response.read(256 * 1024):
            total += len(chunk)
            if total > MAX_BYTES:
                raise RuntimeError("Staging image archive exceeded the transfer limit")
            output.write(chunk)
    print(f"COMPRESSED_BACKEND_CACHE_BYTES={total}", flush=True)
    return image_id


def main():
    instance, container = find_running_backend()
    with tempfile.TemporaryDirectory() as scratch:
        archive = Path(scratch) / "staging-backend.tar.gz"
        image_id = fetch_archive(instance, container, archive)
        subprocess.run(["gzip", "-t", str(archive)], check=True)
        subprocess.run(["docker", "load", "--input", str(archive)], check=True, stdout=subprocess.DEVNULL)
    found = subprocess.check_output(
        ["docker", "image", "inspect", "--format", "{{.Id}} {{.Architecture}}", image_id], text=True
    ).strip()
    if found != f"{image_id} arm64":
        raise SystemExit("Loaded Docker config ID or architecture differs from the running staging backend")
    subprocess.run(["docker", "tag", image_id, RECOVERED_TAG], check=True)
    with open(os.environ["GITHUB_ENV"], "a", encoding="utf-8") as github_env:
        print(f"LIBRARY_RECOVERED_BACKEND_ID={image_id}", file=github_env)
    print(f"RECOVERED_STAGING_BACKEND_CONFIG={image_id}")


if __name__ == "__main__":
    main()
