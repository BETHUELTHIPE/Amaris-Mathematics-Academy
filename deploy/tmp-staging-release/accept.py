"""TEMPORARY: a made-up learner and parent use the progress reports on staging. Prints outcomes only, never addresses."""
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



def until(ready, limit=520):
    end = time.monotonic() + limit
    while time.monotonic() < end:
        now = inside("status")
        if now[ready]:
            return now
        time.sleep(12)
    print("LAST", json.dumps(now), flush=True)
    raise AssertionError("not seen in time: " + ready)


try:
    joined = inside("setup")
    print("JOINED", json.dumps(joined), flush=True)
    assert all(joined.values()), "registration"
    asked = until("asked_and_sent")
    assert asked["page_waiting"] and asked["reports"] == 0 and asked["link_emails"] == 1, "the parent's link"
    print("PARENT_ASKED", flush=True)
    agreed = inside("agree")
    print("PARENT_AGREED", json.dumps(agreed), flush=True)
    assert all(agreed.values()), "the parent's answer"
    sent = until("report_sent")
    assert sent["to_the_parent"], "the wrong address"
    print("REPORT_SENT", json.dumps(sent), flush=True)
    stopped = inside("stop")
    print("PARENT_STOPPED", json.dumps(stopped), flush=True)
    assert all(stopped.values()), "stopping"
    print("PARENT_REPORTS_WORK", flush=True)
finally:
    print("CLOSED", inside("finish"), flush=True)
