"""TEMPORARY: sends inside.py to a running staging backend. Prints yes/no results and counts only."""

import base64
import json
import re
import time
from pathlib import Path

import boto3

C, S = "amaris-ecs-staging", "amaris-web-staging-stateless"
ecs, ssm = (boto3.client(n, region_name="eu-north-1") for n in ("ecs", "ssm"))
task = ecs.describe_tasks(cluster=C, tasks=ecs.list_tasks(cluster=C, serviceName=S)["taskArns"])["tasks"][0]
box = next(c for c in task["containers"] if c["name"] == "backend")
hosts = ecs.describe_container_instances(cluster=C, containerInstances=[task["containerInstanceArn"]])
host = hosts["containerInstances"][0]["ec2InstanceId"]
code = base64.b64encode(Path(__file__).with_name("inside.py").read_bytes()).decode()
command = (
    f"printf '%s' {code} | base64 -d | timeout 70 docker exec -i {box['runtimeId']} python - 2>&1"
    " | grep -E '^(CHECK|[A-Za-z.]*(Error|DoesNotExist))'"
)
sent = ssm.send_command(
    InstanceIds=[host],
    DocumentName="AWS-RunShellScript",
    Parameters={"commands": [command], "executionTimeout": ["90"]},
)["Command"]["CommandId"]
for _ in range(35):
    time.sleep(3)
    try:
        reply = ssm.get_command_invocation(CommandId=sent, InstanceId=host)
    except ssm.exceptions.InvocationDoesNotExist:
        continue
    if reply["Status"] not in ("Pending", "InProgress", "Delayed"):
        break
line = reply["StandardOutputContent"].strip()
if not line.startswith("CHECK "):
    raise SystemExit("Failed: " + (re.match(r"[A-Za-z.]*", line).group() or reply["Status"]))
result = json.loads(line[6:])
print(json.dumps(result, indent=1))
assert all(v for v in result.values() if isinstance(v, bool)), "a check failed"
assert (result["schools"], result["colleges"], result["provinces"]) == (11231, 50, 9), "the school list is incomplete"
