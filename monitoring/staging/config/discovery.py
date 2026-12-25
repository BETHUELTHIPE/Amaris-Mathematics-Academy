"""Tell Prometheus where the running staging website copies are, and pass their metrics on.

A copy counts when ECS says it belongs to the website service. Its task definition name is not
checked: a release once changed that name, and Prometheus then measured nothing.
"""

from __future__ import annotations

import base64
import http.client
import ipaddress
import json
import os
import re
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

REGION = "eu-north-1"
CLUSTER = "amaris-ecs-staging"
SERVICE = "amaris-web-staging-stateless"
CLUSTER_ARN = re.compile(rf"arn:aws:ecs:{REGION}:[0-9]{{12}}:cluster/{CLUSTER}")
TASK_ARN = re.compile(rf"arn:aws:ecs:{REGION}:[0-9]{{12}}:task/{CLUSTER}/[a-fA-F0-9]{{32}}")
FLOWER = "/admin/monitoring/flower/metrics"
MAX_BYTES = 4 * 1024 * 1024


def select_targets(tasks, approved_networks):
    addresses = set()
    for task in tasks:
        arn = task.get("taskArn", "")
        if (
            not TASK_ARN.fullmatch(arn)
            or task.get("group") != f"service:{SERVICE}"
            or not CLUSTER_ARN.fullmatch(str(task.get("clusterArn")))
            or task.get("lastStatus") != "RUNNING"
            or task.get("desiredStatus") != "RUNNING"
            or task.get("healthStatus") != "HEALTHY"
        ):
            continue
        interfaces = [
            dict((detail["name"], detail["value"]) for detail in attachment.get("details", []))
            for attachment in task.get("attachments", [])
            if attachment.get("type") == "ElasticNetworkInterface" and attachment.get("status") == "ATTACHED"
        ]
        if len(interfaces) != 1:
            continue
        try:
            ip = ipaddress.IPv4Address(interfaces[0]["privateIPv4Address"])
        except (KeyError, ipaddress.AddressValueError):
            continue
        if (
            ip.is_private
            and not ip.is_loopback
            and not ip.is_link_local
            and not ip.is_unspecified
            and any(ip in block for block in approved_networks)
        ):
            addresses.add(ip)
    if len(addresses) > 4:
        raise ValueError("Unexpected staging replica count")
    return tuple(str(v) for v in sorted(addresses))


class CurrentTargets:
    def __init__(self, ecs, networks, refresh_s=15, ttl_s=45, clock=time.monotonic):
        self.ecs = ecs
        self.networks = networks
        self.refresh_s = refresh_s
        self.ttl_s = ttl_s
        self.clock = clock
        self.checked_at = float("-inf")
        self.fetched_at = float("-inf")
        self.current = ()
        self.lock = threading.Lock()

    def fetch(self):
        with self.lock:
            now = self.clock()
            if now - self.checked_at >= self.refresh_s:
                self.checked_at = now
                try:
                    result = self.ecs.list_tasks(
                        cluster=CLUSTER, serviceName=SERVICE, desiredStatus="RUNNING", maxResults=25
                    )
                    ids = result.get("taskArns", [])
                    if result.get("nextToken") or len(ids) > 12 or not all(TASK_ARN.fullmatch(i) for i in ids):
                        raise ValueError("Unexpected list of staging web tasks")
                    tasks = self.ecs.describe_tasks(cluster=CLUSTER, tasks=ids).get("tasks", []) if ids else []
                    self.current = select_targets(tasks, self.networks)
                    self.fetched_at = now
                except Exception:
                    # Never emit AWS exception details, account metadata, addresses or credentials.
                    print("staging metrics target discovery unavailable", flush=True)
            return self.current if now - self.fetched_at < self.ttl_s else ()


def atomically_write_file(path, targets):
    tmp = path.with_name(path.name + ".tmp")
    # Stable replica labels use the private IP only inside the Prometheus trust domain.
    # For each replica, Prometheus hits the loopback adapter, not the public site.
    groups = [
        {
            "targets": ["127.0.0.1:8877"],
            "labels": {
                "service": SERVICE,
                "environment": "staging",
                "replica": ip,
                "__metrics_path__": f"/replica/{ip}/metrics",
            },
        }
        for ip in targets
    ]
    tmp.write_text(json.dumps(groups))
    tmp.replace(path)


def adapter(current, allowed_host, flower_host="", flower_login=""):
    website = {"Host": allowed_host, "X-Forwarded-Proto": "https", "Accept": "text/plain;version=0.0.4"}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            return

        def do_GET(self):
            match = re.fullmatch(r"/replica/([0-9.]{7,15})/metrics", self.path)
            if match and match[1] in current.fetch():
                self.relay(match[1], 8000, "/metrics", website, b"# HELP django_")
            elif self.path == "/flower/metrics" and flower_host and flower_login:
                token = base64.b64encode(flower_login.encode()).decode()
                self.relay(flower_host, 5555, FLOWER, {"Authorization": f"Basic {token}"}, b"# HELP flower_")
            else:
                self.send_error(404)

        def relay(self, host, port, path, headers, expected):
            upstream = http.client.HTTPConnection(host, port, timeout=4)
            try:
                upstream.request("GET", path, headers=headers)
                with upstream.getresponse() as response:
                    body = response.read(MAX_BYTES + 1)
                if response.status != 200 or len(body) > MAX_BYTES or expected not in body:
                    self.send_error(502)
                    return
                self.send_response(200)
                self.send_header("Content-Type", "text/plain; version=0.0.4")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            except (OSError, ValueError, http.client.HTTPException):
                self.send_error(502)
            finally:
                upstream.close()

    return Handler


def main():
    import boto3
    from botocore.config import Config

    networks = tuple(ipaddress.IPv4Network(v) for v in os.environ["AMARIS_STAGING_TARGET_SUBNETS"].split(","))
    if not networks or not all(n.is_private and n.prefixlen >= 16 for n in networks):
        raise ValueError("Only explicitly approved private subnets may be monitored")
    host = os.environ["AMARIS_STAGING_DJANGO_HOST"]
    if host not in {"51.20.206.175", "16.171.164.5"}:
        raise ValueError("Unexpected staging Django Host")
    client = boto3.client(
        "ecs", region_name=REGION, config=Config(connect_timeout=3, read_timeout=3, retries={"total_max_attempts": 2})
    )
    current = CurrentTargets(client, networks)
    p = Path(os.environ["AMARIS_PROMETHEUS_DISCOVERY_FILE"])
    if p.name != "staging-django-targets.json":
        raise ValueError("Unexpected discovery file")
    server = ThreadingHTTPServer(
        ("127.0.0.1", 8877),
        adapter(current, host, os.getenv("AMARIS_FLOWER_BIND", ""), os.getenv("FLOWER_BASIC_AUTH", "")),
    )
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        while True:
            atomically_write_file(p, current.fetch())
            time.sleep(5)
    finally:
        server.shutdown()
        server.server_close()


if __name__ == "__main__":
    main()
