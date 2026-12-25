"""TEMPORARY: a made-up student is followed live on staging. Prints outcomes only, never addresses."""
import base64, json, os, re, time
import boto3

REGION, C, S = "eu-north-1", "amaris-ecs-staging", "amaris-web-staging-stateless"
ecs, ssm = (boto3.client(n, region_name=REGION) for n in ("ecs", "ssm"))
RUN = os.environ["GITHUB_RUN_ID"][-6:]
task = ecs.describe_tasks(cluster=C, tasks=ecs.list_tasks(cluster=C, serviceName=S)["taskArns"])["tasks"][0]
box = next(c for c in task["containers"] if c["name"] == "backend")
assert box["imageDigest"] == os.environ["NEW_BACKEND"], "staging is not running this release"
host = ecs.describe_container_instances(cluster=C, containerInstances=[task["containerInstanceArn"]])["containerInstances"][0]["ec2InstanceId"]
code = base64.b64encode(open("deploy/tmp-staging-release/accept_inside.py", "rb").read()).decode()


def inside(mode):
    cmd = f"printf '%s' {code} | base64 -d | timeout 70 docker exec -i {box['runtimeId']} python - {mode} {RUN} 2>&1 | grep -E '^(ACCEPT|FAILED|[A-Za-z.]*Error)'"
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
        print("INSIDE", mode, r["Status"], re.sub(r"[\w.+-]+@[\w.-]+", "EMAIL", line)[:400])
        raise SystemExit(1)
    return json.loads(line[7:])


try:
    seen = inside("follow")
    print("FOLLOWED", json.dumps(seen), flush=True)
    assert all(seen.values()), "the live view"
    print("LIVE_VIEW_WORKS", flush=True)
finally:
    print("CLOSED", inside("finish"), flush=True)
