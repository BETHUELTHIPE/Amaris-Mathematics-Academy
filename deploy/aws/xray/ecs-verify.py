"""Check that actual staging ECS requests and one synthetic task reach X-Ray and CloudWatch."""

import datetime
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time
from urllib.request import urlopen

import boto3

REGION = "eu-north-1"
GROUP = "/amaris/mathematics-academy/staging"
CLUSTER = "amaris-ecs-staging"
EDGE = "i-02855f007d15af597"
ORIGIN = "https://16.171.164.5"
SHA = os.environ["BACKEND_SHA"]
TRACE_ID = re.compile(r"1-[0-9a-f]{8}-[0-9a-f]{24}")

session = boto3.Session(region_name=REGION)
ecs = session.client("ecs")
xray = session.client("xray")
logs = session.client("logs")


def proof(trace_id, component, operation):
    rows = xray.batch_get_traces(TraceIds=[trace_id])["Traces"]
    for row in rows:
        for segment in row["Segments"]:
            doc = json.loads(segment["Document"])
            annotations = doc.get("annotations", {})
            if (doc["name"] == f"amaris-{component}-staging"
                    and doc.get("service", {}).get("version") == SHA
                    and annotations.get("environment") == "staging"
                    and (operation is None or annotations.get("operation") == operation)):
                return True
    return False


def ids_from_logs(start, event, component):
    fields = ("xray_trace_id", event)
    for page in logs.get_paginator("filter_log_events").paginate(
        logGroupName=GROUP, startTime=int(start * 1000), filterPattern=" ".join(fields)
    ):
        for row in page["events"]:
            if f"/{component}/" not in row["logStreamName"]:
                continue
            match = TRACE_ID.search(row["message"])
            if match:
                yield match[0], row["logStreamName"]


def wait_for_web(start):
    deadline = time.monotonic() + 125
    while time.monotonic() < deadline:
        for trace_id, _stream in ids_from_logs(start, "xray_request", "backend"):
            if proof(trace_id, "web", "HTTP GET"):
                print(f"PASS: staging Django trace {trace_id} is present in CloudWatch Logs and X-Ray.", flush=True)
                return
        time.sleep(6)
    raise RuntimeError("No matching live Django request trace reached both services")


def check_private_export(start):
    deadline = time.monotonic() + 105
    begin = datetime.datetime.fromtimestamp(start, datetime.UTC)
    while time.monotonic() < deadline:
        for page in xray.get_paginator("get_trace_summaries").paginate(
            StartTime=begin, EndTime=datetime.datetime.now(datetime.UTC),
            FilterExpression='service("amaris-web-staging")', Sampling=False,
        ):
            for row in page["TraceSummaries"]:
                if proof(row["Id"], "web", "HTTP GET"):
                    print(f"PASS: private ECS candidate exported Django trace {row['Id']}.", flush=True)
                    return
        time.sleep(6)
    raise RuntimeError("The private Django candidate did not export a version-matched trace")


def web_probe(mode, *nodes):
    start = time.time()
    if mode == "private":
        assert nodes and all(re.fullmatch(r"10\.86\.0\.\d{1,3}", node) for node in nodes)
        script = Path(os.environ["RUNNER_TEMP"]) / "xray-web-host.sh"
        # Bound the probe. At 5 percent sampling, 96 successful requests give
        # more than a 99 percent chance of at least one recorded server span.
        script.write_text("""#!/usr/bin/env bash
set -euo pipefail
for index in {1..96}; do
  code="$(curl --noproxy '*' --silent --show-error --max-time 3 \\
    -o /dev/null -w '%{http_code}' -H 'Host: 16.171.164.5' "http://$1:8081/api/v1/student/library/")"
  [[ "$code" == 401 || "$code" == 403 ]]
done
""")
        subprocess.run(["bash", "deploy/aws/ecs/run-on-host.sh", EDGE, str(script), nodes[0]], check=True)
        check_private_export(start)
    else:
        with urlopen(ORIGIN + "/health/version/", timeout=12) as reply:
            assert json.load(reply)["git_sha"] == SHA
        for _ in range(96):
            with urlopen(ORIGIN + "/api/v1/courses/", timeout=10) as reply:
                assert reply.status == 200
        wait_for_web(start)


def worker_probe():
    service = "amaris-staging-singleton-jobs"
    arns = ecs.list_tasks(cluster=CLUSTER, serviceName=service, desiredStatus="RUNNING")["taskArns"]
    task, = ecs.describe_tasks(cluster=CLUSTER, tasks=arns)["tasks"]
    assert task["taskDefinitionArn"] == os.environ["JOBS_TASK"]
    containers = {c["name"]: c for c in task["containers"]}
    assert all(containers[name].get("healthStatus") == "HEALTHY"
               for name in ("celery-worker", "celery-beat"))
    host, = ecs.describe_container_instances(
        cluster=CLUSTER, containerInstances=[task["containerInstanceArn"]]
    )["containerInstances"]
    start = time.time()
    response = subprocess.run(
        ["bash", "deploy/aws/ecs/run-on-host.sh", host["ec2InstanceId"],
         str(Path(os.environ["XRAY_RELEASE_DIR"]) / "worker-canary.sh"), task["taskArn"].rsplit("/", 1)[-1]],
        check=True, text=True, capture_output=True,
    )
    trace_id = response.stdout.strip()
    assert TRACE_ID.fullmatch(trace_id)
    deadline = time.monotonic() + 150
    while time.monotonic() < deadline:
        if proof(trace_id, "celery", None) and any(
            found == trace_id for found, _ in ids_from_logs(start, "xray_worker_canary", "celery-worker")
        ):
            print(f"PASS: live Celery worker trace {trace_id} matches CloudWatch Logs and X-Ray.", flush=True)
            return
        time.sleep(6)
    raise RuntimeError("The live worker's canary did not reach both X-Ray and CloudWatch Logs")


if __name__ == "__main__":
    if sys.argv[1] == "worker":
        worker_probe()
    else:
        web_probe(*sys.argv[1:])
