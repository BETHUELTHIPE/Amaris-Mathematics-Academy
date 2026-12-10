"""Render the guarded AWS staging ECS inline proxy correlation change.

This command only transforms a task definition supplied via stdin. It cannot
register a task definition, start a task, or alter the running service.
"""
import argparse
from copy import deepcopy
import hashlib
import json
import re
import sys

FORMAT = """log_format amaris_request_json escape=json '{"event":"request.complete","component":"nginx","request_id":"AMR-$request_id","status":$status,"duration_s":$request_time}';
map $uri $amaris_log_request {
    =/__alb/ready 0;
    ~^/health/ 0;
    default 1;
}
"""
SERVER_DIRECTIVES = '''access_log /dev/stdout amaris_request_json if=$amaris_log_request;
    proxy_hide_header X-Correlation-ID;
    add_header X-Correlation-ID "AMR-$request_id" always;'''
PROTO = "proxy_set_header X-Forwarded-Proto https;"


def patch_command(command, host):
    if (len(command) != 3 or command[0].rsplit("/", 1)[-1] not in ("sh", "bash")
            or not re.fullmatch(r"-[eluc]*c[elu]*", command[1])):
        raise ValueError("Unexpected Nginx gateway command structure")
    text = command[2]
    if f"proxy_set_header Host {host};" not in text or "listen 8080 default_server;" not in text:
        raise ValueError("Not the verified ECS gateway template")
    if text.count("access_log off;") != 1 or text.count(PROTO) != 3 or "amaris_request_json" in text:
        raise ValueError("Proxy configuration differs from the validated baseline")
    if len(re.findall(r"(?m)^server\s+\{$", text)) != 1:
        raise ValueError("Unexpected number of proxy servers")
    if re.search(r"(?m)^\s*(?:add_header|proxy_hide_header|proxy_set_header)\s+X-Correlation-ID\b", text, re.I):
        raise ValueError("Existing request ID rules require a manual merge")
    result = re.sub(r"(?m)^server\s+\{$", FORMAT + r"server {", text)
    result = result.replace("access_log off;", SERVER_DIRECTIVES, 1)
    result = re.sub(
        rf"(?m)^([ \t]*){re.escape(PROTO)}$",
        lambda m: m[0] + "\n" + m[1] + 'proxy_set_header X-Correlation-ID "AMR-$request_id";',
        result,
    )
    return [command[0], command[1], result]


def patch_task(task):
    task = deepcopy(task.get("taskDefinition", task))
    if task.get("family") != "amaris-ecs-staging-alb-web" or task.get("revision") != 44:
        raise ValueError("Refusing a task definition other than the verified staging baseline :44")
    candidates = [c for c in task["containerDefinitions"] if c["name"] == "cms"]
    if len(candidates) != 1:
        raise ValueError("Expected exactly one gateway container")
    gateway = candidates[0]
    entry = gateway.get("entryPoint") or []
    command = gateway.get("command") or []
    if not command:
        raise ValueError("Expected runtime command data")
    patched = patch_command([*entry, *command], "16.171.164.5")
    gateway["command"] = patched[len(entry):]
    return task


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--verify", action="store_true", help="Print only a safe fingerprint of the validated candidate")
    args = p.parse_args()
    t = patch_task(json.load(sys.stdin))
    if args.verify:
        gateway = next(c for c in t["containerDefinitions"] if c["name"] == "cms")
        digest = hashlib.sha256(gateway["command"][-1].encode()).hexdigest()
        print(json.dumps({"family":t["family"],"revision":t["revision"],"candidate_proxy_sha256":digest}))
    else:
        json.dump(t, sys.stdout)


if __name__ == "__main__":
    main()
