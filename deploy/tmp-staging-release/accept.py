"""TEMPORARY: a test student and tutor join staging and get their numbers by email. Prints outcomes only, never addresses."""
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
    joined = inside("setup")
    print("JOINED", json.dumps(joined), flush=True)
    assert all(joined["refused_without"].values()), "someone was registered with a detail missing"
    print("DETAILS_REQUIRED", flush=True)
    last = None
    for _ in range(20):
        now = inside("status")
        if now != last:
            print(time.strftime("%H:%M:%S"), "STATUS", json.dumps(now), flush=True)
            last = now
        if now["student_emailed"] and now["tutor_emailed"]:
            break
        time.sleep(8)
    assert now["student_emailed"] and now["tutor_emailed"], "an email was not sent"
    assert re.fullmatch(r"STU-\d{4}-\d{5,}", now["student_number"]) and re.fullmatch(r"TUT-\d{4}-\d{5,}", now["tutor_number"]), "number"
    assert now["website_shows"] == now["keeps_access_with_a_gap"] == now["student_number"] and now["emails"] == 2, "website or repeated email"
    assert now["without_number"] == 0 and now["in_registers"] == [True, True] and now["excel"] == [True, True], "registers"
    print("NUMBERS_WORK", flush=True)
finally:
    print("CLOSED", inside("finish"), flush=True)
