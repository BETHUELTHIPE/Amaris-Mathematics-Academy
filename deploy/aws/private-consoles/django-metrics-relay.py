"""Expose stock Django metrics from local ECS web tasks to the private Prometheus host."""

import json
import re
import subprocess
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ADDRESS, PROMETHEUS = sys.argv[1:]
PORT = 9818
FAMILY = "amaris-ecs-staging-alb-web"
MAX_METRICS = 8 * 1024 * 1024


def running_web_containers():
    result = subprocess.check_output(
        [
            "docker", "ps", "--no-trunc", "--quiet",
            "--filter", "label=com.amazonaws.ecs.container-name=backend",
            "--filter", f"label=com.amazonaws.ecs.task-definition-family={FAMILY}",
        ],
        timeout=3,
        text=True,
    )
    return sorted(row for row in result.splitlines() if re.fullmatch(r"[0-9a-f]{64}", row))


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *_args):
        pass

    def reply(self, status, body, content_type):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.client_address[0] not in {PROMETHEUS, ADDRESS}:
            self.send_error(403)
            return
        try:
            containers = running_web_containers()
            if self.path == "/targets":
                targets = [
                    {
                        "targets": [f"{ADDRESS}:{PORT}"],
                        "labels": {"__metrics_path__": "/metrics/" + container, "instance": f"{ADDRESS}/{index}"},
                    }
                    for index, container in enumerate(containers, start=1)
                ]
                self.reply(200, json.dumps(targets).encode(), "application/json")
                return
            match = re.fullmatch(r"/metrics/([0-9a-f]{64})", self.path)
            if not match or match[1] not in containers:
                self.send_error(404)
                return
            pid = subprocess.check_output(
                ["docker", "inspect", "--format", "{{.State.Pid}}", match[1]], timeout=3, text=True,
            ).strip()
            if not pid.isascii() or not pid.isdecimal() or int(pid) <= 1:
                self.send_error(503)
                return
            metrics = subprocess.check_output(
                [
                    "nsenter", "--target", pid, "--net", "--",
                    "curl", "--silent", "--fail", "--max-time", "5", "--max-filesize", str(MAX_METRICS),
                    "--header", "Host: 16.171.164.5", "--header", "X-Forwarded-Proto: https",
                    "http://127.0.0.1:8000/metrics",
                ],
                timeout=6,
            )
            self.reply(200, metrics, "text/plain; version=0.0.4; charset=utf-8")
        except (OSError, subprocess.SubprocessError):
            self.send_error(503)


if __name__ == "__main__":
    ThreadingHTTPServer((ADDRESS, PORT), Handler).serve_forever()

