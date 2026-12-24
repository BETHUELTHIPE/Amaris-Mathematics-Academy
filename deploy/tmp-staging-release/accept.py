"""TEMPORARY: add courses from a spreadsheet on staging, publish them and list them, then undo it all."""
import base64, json, re, time
import boto3

R, C, S, SITE = "eu-north-1", "amaris-ecs-staging", "amaris-web-staging-stateless", "https://16.171.164.5"
ecs, ssm = (boto3.client(n, region_name=R) for n in ("ecs", "ssm"))
svc = ecs.describe_services(cluster=C, services=[S])["services"][0]
print("VERSION", svc["taskDefinition"].split(":")[-1], flush=True)
task = ecs.describe_tasks(cluster=C, tasks=ecs.list_tasks(cluster=C, serviceName=S)["taskArns"])["tasks"][0]
box = next(c for c in task["containers"] if c["name"] == "backend")
host = ecs.describe_container_instances(cluster=C, containerInstances=[task["containerInstanceArn"]])["containerInstances"][0]["ec2InstanceId"]
code = base64.b64encode(open("deploy/tmp-staging-release/accept_inside.py", "rb").read()).decode()


def inside(mode, extra):
    assert re.fullmatch(r"[A-Za-z0-9:_.=-]+", str(extra))
    cmd = f"printf '%s' {code} | base64 -d | timeout 70 docker exec -i {box['runtimeId']} python - {mode} '{extra}' 2>&1 | grep -E '^(ACCEPT|[A-Za-z.]*Error)'"
    cid = ssm.send_command(InstanceIds=[host], DocumentName="AWS-RunShellScript", Parameters={"commands": [cmd], "executionTimeout": ["90"]})["Command"]["CommandId"]
    for _ in range(30):
        time.sleep(3)
        try:
            r = ssm.get_command_invocation(CommandId=cid, InstanceId=host)
        except ssm.exceptions.InvocationDoesNotExist:
            continue
        if r["Status"] not in ("Pending", "InProgress", "Delayed"):
            break
    line = r["StandardOutputContent"].strip()
    if not line.startswith("ACCEPT "):
        raise SystemExit(f"INSIDE {mode} {r['Status']} {line.split(':')[0][:80]}")
    return json.loads(line[7:])


result = inside("courses", "x")
print(result, flush=True)
assert result == {"form": 200, "bad": True, "added": 40, "listed_as_draft": 0, "published": 40, "ncv": 13, "left": 0}
print("COURSES_OK")
