#!/bin/bash
# SSM read-only probe of one verified green replica; do not run against the blue listener.
set -euo pipefail
[[ "${1:-}" =~ ^[a-f0-9]{32}$ && "${2:-}" =~ ^[a-f0-9]{40}$ ]]
[[ "${3:-}" =~ ^sha256:[a-f0-9]{64}$ ]]
task="arn:aws:ecs:eu-north-1:110156539003:task/amaris-ecs-staging/$1"
container="$(docker ps -q --filter "label=com.amazonaws.ecs.task-arn=$task" --filter label=com.amazonaws.ecs.container-name=backend)"
[[ "$container" =~ ^[a-f0-9]{12,64}$ ]]
image="$(docker inspect --format '{{.Config.Image}}' "$container")"
test "$image" = "110156539003.dkr.ecr.eu-north-1.amazonaws.com/amaris-staging-frontend@$3"
timeout --kill-after=2 19 docker exec -i "$container" python - "$2" <<'PY'
import http.client
import json
import sys


def json_get(path):
    conn = http.client.HTTPConnection("127.0.0.1", 8080, timeout=3)
    try:
        conn.request("GET", path, headers={"Host": "16.171.164.5", "X-Forwarded-Proto": "https"})
        response = conn.getresponse()
        if response.status != 200 or not response.getheader("Content-Type", "").startswith("application/json"):
            raise RuntimeError(f"Candidate GET {path} returned unexpected status {response.status}")
        data = response.read(256 * 1024 + 1)
        if len(data) > 256 * 1024:
            raise RuntimeError("Candidate response above gate limit")
        return json.loads(data)
    finally:
        conn.close()


if json_get("/health/version/").get("git_sha") != sys.argv[1]:
    raise RuntimeError("Candidate release metadata did not match the sealed image")
if json_get("/health/live/").get("status") != "ok" or json_get("/health/ready/").get("status") != "ready":
    raise RuntimeError("Candidate health contract failed")
deps = json_get("/health/dependencies/")
if deps.get("status") != "ok" or not all(deps.get("dependencies", {}).get(k) is True for k in ("postgresql", "redis")):
    raise RuntimeError("Candidate database or broker not ready")
if not isinstance(json_get("/api/v1/settings/"), dict):
    raise RuntimeError("Candidate public settings API did not return a JSON record")
print("PASS_STAGING_CANDIDATE_GETS")
PY
