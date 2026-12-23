"""TEMPORARY: put the scheduler back beside staging's job worker. Bethuel approved this on 2026-12-23 at 12:18 UTC ("Yes, turn them on").

It uses the scheduler setup from task version 18, with the worker's present image, settings and secrets, and still holds back
the notices for old video requests. If it does not come up healthy, the service goes back to the version it had."""
import copy, time
exec(open("deploy/tmp-staging-release/look.py").read().split("\nWEB = ")[0])
S = "amaris-staging-singleton-jobs"
svc = lambda: ecs.describe_services(cluster=C, services=[S])["services"][0]
start = svc()
assert (start["desiredCount"], start["runningCount"], start["pendingCount"]) == (1, 1, 0)
assert start["deploymentConfiguration"]["maximumPercent"] == 100, "two schedulers could overlap"
old = start["taskDefinition"]
now = ecs.describe_task_definition(taskDefinition=old)["taskDefinition"]
worker, = now["containerDefinitions"]
beat = copy.deepcopy(next(c for c in ecs.describe_task_definition(taskDefinition=now["family"] + ":18")["taskDefinition"]["containerDefinitions"] if c["name"] == "celery-beat"))
for k in ("image", "entryPoint", "environment", "secrets", "logConfiguration", "mountPoints"):
    if k in worker: beat[k] = copy.deepcopy(worker[k])
    else: beat.pop(k, None)
text = " ".join(beat["entryPoint"])
assert "deliver-video-request-notifications" in text and "!=" in text, "old video notices would be sent"
beat["dependsOn"] = [d for d in beat.get("dependsOn", []) if d["containerName"] == worker["name"]]
say("SCHEDULER memory", beat.get("memoryReservation"), beat.get("memory"), "health check", bool(beat.get("healthCheck")), "essential", beat.get("essential"))
new = {k: v for k, v in now.items() if k in ecs.meta.service_model.operation_model("RegisterTaskDefinition").input_shape.members}
new["containerDefinitions"] = [worker, beat]
target = ecs.register_task_definition(**new)["taskDefinition"]["taskDefinitionArn"]
def task():
    a = ecs.list_tasks(cluster=C, serviceName=S)["taskArns"]
    t = ecs.describe_tasks(cluster=C, tasks=a)["tasks"] if a else []
    return next((x for x in t if x["taskDefinitionArn"] == target and x["lastStatus"] == "RUNNING"), None)
try:
    ecs.update_service(cluster=C, service=S, taskDefinition=target)
    for _ in range(48):
        t = task()
        if t and all(c["lastStatus"] == "RUNNING" and c.get("healthStatus") in ("HEALTHY", None, "UNKNOWN" if not beat.get("healthCheck") else "HEALTHY") for c in t["containers"]): break
        time.sleep(5)
    else: raise RuntimeError("the scheduler did not become healthy")
    time.sleep(40)
    rid = next(c["runtimeId"] for c in t["containers"] if c["name"] == "celery-beat"); host = hosts[t["containerInstanceArn"]]
    cid = ssm.send_command(InstanceIds=[host], DocumentName="AWS-RunShellScript", Parameters={"commands": [f"docker logs {rid} 2>&1 | grep -oE 'Sending due task [a-z-]+' | sort | uniq -c"], "executionTimeout": ["30"]})["Command"]["CommandId"]
    time.sleep(6)
    sent = ssm.get_command_invocation(CommandId=cid, InstanceId=host)["StandardOutputContent"]
    say("SCHEDULED", " | ".join(x.strip() for x in sent.splitlines()))
    assert "deliver-live-class-confirmation" in sent and "deliver-transactional-email" in sent and "video-request-notifications" not in sent
    assert task(), "the task did not stay up"
except BaseException:
    say("EVENTS", [e["message"][:200] for e in svc()["events"][:3]])
    ecs.update_service(cluster=C, service=S, taskDefinition=old)
    say("put back", old)
    raise
say("DONE", target)
