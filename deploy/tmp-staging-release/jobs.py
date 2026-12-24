"""Run staging's background jobs (worker and scheduler) on the released backend, or put the old version back."""
import os, re, time
import boto3

R, C, S, OLD = "eu-north-1", "amaris-ecs-staging", "amaris-staging-singleton-jobs", "amaris-ecs-staging-singleton-jobs:27"
REPO = "amaris-staging-frontend"
NEW = os.environ["NEW_BACKEND"]
OLD_DIGEST = "sha256:dc65538476b94a63701fe4cbf813bd7bb95722fbd01d27e1d4d3bb769eed53f5"
ecs, ecr, ssm = (boto3.client(n, region_name=R) for n in ("ecs", "ecr", "ssm"))
say = lambda *a: print("JOBS", *a, flush=True)
service = lambda: ecs.describe_services(cluster=C, services=[S])["services"][0]


def check(ok, message):
    if not ok:
        raise RuntimeError(message)


def running(arn):
    s = service()
    arns = ecs.list_tasks(cluster=C, serviceName=S, desiredStatus="RUNNING")["taskArns"]
    tasks = ecs.describe_tasks(cluster=C, tasks=arns)["tasks"] if arns else []
    return (s["taskDefinition"] == arn and s["runningCount"] == 1 and s["pendingCount"] == 0 and len(s["deployments"]) == 1
            and len(tasks) == 1 and tasks[0]["taskDefinitionArn"] == arn and tasks[0].get("healthStatus") == "HEALTHY" and tasks[0])


def wait(arn, limit=300):
    end = time.monotonic() + limit
    while time.monotonic() < end:
        if task := running(arn):
            return task
        time.sleep(5)
    raise TimeoutError("jobs did not become healthy")


old = service()["taskDefinition"]
check(re.fullmatch(r"sha256:[0-9a-f]{64}", NEW) and old.endswith("/" + OLD) and running(old), "jobs are not in the expected state")
spec = ecs.describe_task_definition(taskDefinition=old)["taskDefinition"]
fields = ecs.meta.service_model.operation_model("RegisterTaskDefinition").input_shape.members
new = {k: v for k, v in spec.items() if k in fields}
check([c["name"] for c in new["containerDefinitions"]] == ["celery-worker", "celery-beat"], "unexpected containers")
for box in new["containerDefinitions"]:
    check(box["image"].endswith("@" + OLD_DIGEST), "unexpected old image")
    box["image"] = box["image"].split("@")[0] + "@" + NEW
    settings = {"AMARIS_LIVE_CLASS_RECORDING_S3_BUCKET": "amaris-staging-class-recordings-110156539003",
                "AMARIS_LIVE_CLASS_RECORDING_KEEP_DAYS": "365", "AMARIS_LIVE_CLASS_RECORDING_ENABLED": "true"}
    check(not settings.keys() & {e["name"] for e in box["environment"]}, "recording settings already exist")
    box["environment"] += [{"name": k, "value": v} for k, v in settings.items()]
image = ecr.batch_get_image(repositoryName=REPO, imageIds=[{"imageDigest": NEW}])["images"][0]
ecr.put_image(repositoryName=REPO, imageManifest=image["imageManifest"], imageManifestMediaType=image["imageManifestMediaType"],
              imageTag=f"inuse-jobs-backend-{os.environ['GITHUB_RUN_ID']}-{os.environ['GITHUB_RUN_ATTEMPT']}")
candidate = ecs.register_task_definition(**new)["taskDefinition"]["taskDefinitionArn"]
try:
    ecs.update_service(cluster=C, service=S, taskDefinition=candidate)
    task = wait(candidate)
    say("started", candidate.rsplit("/", 1)[-1])
    time.sleep(330)  # The upload reminders run every five minutes.
    check((wait(candidate, 30))["taskArn"] == task["taskArn"], "jobs restarted")
    host = ecs.describe_container_instances(cluster=C, containerInstances=[task["containerInstanceArn"]])["containerInstances"][0]["ec2InstanceId"]
    worker = next(c for c in task["containers"] if c["name"] == "celery-worker")["runtimeId"]
    cmd = (f"docker logs {worker} 2>&1 | grep -E 'succeeded in' | grep -oE 'content[.a-z_]+' | sort | uniq -c | sed 's/^/DONE /'; "
           f"docker logs {worker} 2>&1 | grep -cE 'raised unexpected|unregistered task' | sed 's/^/FAULTS /'; docker stats --no-stream --format 'MEMORY {{{{.MemUsage}}}}' {worker}; rm -f /tmp/j.$$")
    cid = ssm.send_command(InstanceIds=[host], DocumentName="AWS-RunShellScript", Parameters={"commands": [cmd], "executionTimeout": ["40"]})["Command"]["CommandId"]
    for _ in range(20):
        time.sleep(3)
        try:
            r = ssm.get_command_invocation(CommandId=cid, InstanceId=host)
        except ssm.exceptions.InvocationDoesNotExist:
            continue
        if r["Status"] not in ("Pending", "InProgress", "Delayed"):
            break
    for line in r["StandardOutputContent"].splitlines():
        if re.match(r"(DONE|FAULTS|MEMORY) ", line):
            say(line)
    check("content.tasks.remind_tutors_to_upload_recordings" in r["StandardOutputContent"], "the upload reminder job has not run")
    check("FAULTS 0" in r["StandardOutputContent"], "a job failed")
    say("RELEASED")
except BaseException:
    ecs.update_service(cluster=C, service=S, taskDefinition=old)
    wait(old)
    say("PUT BACK", OLD)
    raise
