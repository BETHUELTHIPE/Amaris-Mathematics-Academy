"""Privately start the rollback pair one image at a time on idle Stockholm capacity."""
import json
import os
import re
import subprocess
import time

REGION = "eu-north-1"
ACCOUNT = "110156539003"
CLUSTER = "amaris-ecs-staging"
SERVICE = "amaris-web-staging-stateless"
REPO = "amaris-staging-frontend"
REGISTRY = f"{ACCOUNT}.dkr.ecr.{REGION}.amazonaws.com"
ACTIVE = "sha256:520f374e326f0a436258d8b2ce408966310490aad36a9f9bb65da8589726b1cd"
ROLLBACK = "sha256:0b54316d36c0abc5159f82ba1ed985b7fe9db9b980323e09a883f1242e28a944"
FRONTEND = "sha256:ed26fbbe92e56f97e75dbcd064605951a731ace3a34145230124c0431fcdd2e6"
BACKEND_RUN = """python -c 'import django; assert django.get_version()=="5.2.20"'
python manage.py check --verbosity 0
python manage.py shell -c 'from django.conf import settings; assert not settings.SCHOOLS_PORTAL_ENABLED'
printf 'PRIVATE_ECS_ROLLBACK_BACKEND_OK\n'"""
FRONTEND_RUN = r"""test "$(node -p 'process.arch')" = arm64
for f in /app/server.js /app/frontend/server.js /app/.next/standalone/server.js; do
    if [ -f "$f" ]; then server="$f"; break; fi
done
test -n "${server-}"
PORT=3000 HOSTNAME=127.0.0.1 node "$server" &
pid=$!
trap 'kill "$pid" 2>/dev/null || true' EXIT
node -e '
(async()=>{for(let i=0;i<25;i++){
 try{const r=await fetch("http://127.0.0.1:3000/",{redirect:"manual",signal:AbortSignal.timeout(3500)});
 if(r.status>=200&&r.status<400){console.log("PRIVATE_ECS_ROLLBACK_FRONTEND_OK");return;}
 }catch{}
 await new Promise(r=>setTimeout(r,700));
}process.exit(1);})();'"""


def aws(*args):
    result = subprocess.run(["aws", "--region", REGION, *args, "--output", "json"],
                            capture_output=True, text=True, timeout=35)
    if result.returncode:
        reason = re.search(r"\(([^()]{1,80})\)", result.stderr)
        raise RuntimeError(f"{args[0]} {args[1]} failed: {reason.group(1) if reason else 'AWS request rejected'}")
    return json.loads(result.stdout) if result.stdout.strip() else {}


def image(digest):
    return f"{REGISTRY}/{REPO}@{digest}"


def main():
    assert os.environ.get("AWS_REGION") == REGION
    assert aws("sts", "get-caller-identity")["Account"] == ACCOUNT
    service, = aws("ecs", "describe-services", "--cluster", CLUSTER, "--services", SERVICE)["services"]
    assert service["runningCount"] == service["desiredCount"] == 2 and service["pendingCount"] == 0
    active = aws("ecs", "describe-task-definition", "--task-definition", service["taskDefinition"])["taskDefinition"]
    containers = {d["name"]: d for d in active["containerDefinitions"]}
    assert containers["backend"]["image"] == image(ACTIVE) and containers["frontend"]["image"] == image(FRONTEND)
    assert active["networkMode"] == "awsvpc"
    network = service["networkConfiguration"]["awsvpcConfiguration"]
    assert network["subnets"] and network["securityGroups"]
    execution_role = active["executionRoleArn"]
    assert execution_role.startswith(f"arn:aws:iam::{ACCOUNT}:role/")
    logging = containers["backend"]["logConfiguration"]
    assert logging["logDriver"] == "awslogs"
    group = logging["options"]["awslogs-group"]
    assert logging["options"].get("awslogs-region", REGION) == REGION
    for digest in (ROLLBACK, FRONTEND):
        confirmed, = aws("ecr", "describe-images", "--repository-name", REPO,
                         "--image-ids", "imageDigest=" + digest)["imageDetails"]
        assert confirmed["imageDigest"] == digest
    arns = aws("ecs", "list-container-instances", "--cluster", CLUSTER,
               "--status", "ACTIVE")["containerInstanceArns"]
    assert arns, "No existing staging host connected"
    hosts = aws("ecs", "describe-container-instances", "--cluster", CLUSTER,
                "--container-instances", *arns)["containerInstances"]
    idle = []
    for host in hosts:
        cpu_mem = {r["name"]: r.get("integerValue", 0) for r in host["remainingResources"]}
        attrs = {a["name"]: a.get("value") for a in host["attributes"]}
        if (host["agentConnected"] and host["runningTasksCount"] == host["pendingTasksCount"] == 0
            and attrs.get("ecs.cpu-architecture") == "arm64"
            and cpu_mem.get("MEMORY", 0) >= 2048 and cpu_mem.get("CPU", 0) >= 1024):
            idle.append(host["containerInstanceArn"])
    assert idle, "No idle existing Stockholm ARM64 host; no task started"
    seq = re.sub(r"[^0-9]", "", os.environ.get("GITHUB_RUN_ID", "")) or "manual"
    for component, digest, command, marker in (
        ("backend", ROLLBACK, BACKEND_RUN, "PRIVATE_ECS_ROLLBACK_BACKEND_OK"),
        ("frontend", FRONTEND, FRONTEND_RUN, "PRIVATE_ECS_ROLLBACK_FRONTEND_OK"),
    ):
        task = None
        definition = None
        prefix = f"rollback-isolated-{seq}-{component}"
        try:
            config = {
                "family": f"amaris-staging-tracking-rollback-{component}-check",
                "executionRoleArn": execution_role,
                "networkMode": "awsvpc",
                "requiresCompatibilities": ["EC2"],
                "runtimePlatform": {"cpuArchitecture":"ARM64", "operatingSystemFamily":"LINUX"},
                "containerDefinitions": [{
                    "name": component, "image": image(digest), "essential": True, "cpu": 512, "memory": 1024,
                    "entryPoint": ["/bin/sh", "-ec"], "command": [command],
                    "environment": [{"name": k, "value": v} for k, v in {
                        "DJANGO_DEBUG": "true", "SUPABASE_DATABASE_REQUIRED": "false",
                        "DATABASE_URL": "sqlite:////tmp/isolated-rollback.sqlite3", "SCHOOLS_PORTAL_ENABLED":"false",
                        "DJANGO_SECRET_KEY": "isolated-non-secret-django-check", "AMARIS_OTEL_ENABLED":"false",
                    }.items()] if component == "backend" else [],
                    "logConfiguration": {"logDriver":"awslogs","options":{
                        "awslogs-group":group, "awslogs-region":REGION,"awslogs-stream-prefix":prefix,
                    }},
                }],
                "tags": [{"key":"Environment","value":"staging"},{"key":"Scope","value":"isolated-rollback-check"}],
            }
            definition = aws("ecs", "register-task-definition", "--cli-input-json", json.dumps(config))[
                "taskDefinition"]["taskDefinitionArn"]
            response = aws("ecs", "start-task", "--cluster", CLUSTER, "--task-definition", definition,
                           "--container-instances", idle[0], "--started-by", prefix[:32],
                           "--network-configuration", json.dumps({"awsvpcConfiguration":{
                               "subnets": network["subnets"], "securityGroups": network["securityGroups"],
                               "assignPublicIp":"DISABLED"}}))
            assert not response.get("failures"), "Idle-host task placement rejected"
            task, = [t["taskArn"] for t in response["tasks"]]
            for _ in range(24):
                current, = aws("ecs", "describe-tasks", "--cluster", CLUSTER, "--tasks", task)["tasks"]
                if current["lastStatus"] == "STOPPED":
                    container, = current["containers"]
                    if container.get("exitCode") != 0:
                        stream = f"{prefix}/{component}/{task.rsplit('/', 1)[-1]}"
                        try:
                            result = aws("logs", "get-log-events", "--log-group-name", group, "--log-stream-name", stream,
                                         "--limit", "15")
                            for e in result.get("events", []):
                                if re.search(r"Error|not found|Traceback|failed", e["message"], re.I):
                                    print(e["message"][:190], flush=True)
                        except RuntimeError:
                            pass
                        raise RuntimeError(f"Isolated {component} task did not pass")
                    print(marker, flush=True)
                    break
                time.sleep(7)
            else:
                raise RuntimeError(f"Isolated {component} check timed out")
        finally:
            if task:
                try:
                    aws("ecs", "stop-task", "--cluster", CLUSTER, "--task", task,
                        "--reason", "End isolated staging rollback rehearsal")
                except RuntimeError:
                    print("Check ephemeral-task cleanup", flush=True)
            if definition:
                aws("ecs", "deregister-task-definition", "--task-definition", definition)
    after, = aws("ecs", "describe-services", "--cluster", CLUSTER, "--services", SERVICE)["services"]
    assert after["taskDefinition"] == service["taskDefinition"] and after["runningCount"] == 2
    print("PRIVATE_ECS_ROLLBACK_PAIR_CHECK_PASSED_WITHOUT_TRAFFIC_CHANGE", flush=True)


if __name__ == "__main__":
    main()
