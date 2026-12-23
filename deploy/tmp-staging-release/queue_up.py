"""TEMPORARY: bring staging's job queue back as an ECS service, with the job worker paused until the backlog is counted.
Bethuel approved this on 2026-12-23 at 11:37 UTC ("Yes, restart the queue and finish")."""
import os, time
exec(open("deploy/tmp-staging-release/look.py").read().split("\nWEB = ")[0])  # clients, say(), run(), ENV
W, Q, HOST = "amaris-staging-singleton-jobs", "amaris-staging-valkey-recovery", "amaris-ecs-staging-private-16gib"
def svc(n): return next((s for s in ecs.describe_services(cluster=C, services=[n])["services"] if s["status"] == "ACTIVE"), None)
def wait(name, tries, ok):
    for _ in range(tries):
        if ok(svc(name)): return
        time.sleep(5)
    raise SystemExit("Timed out: " + name)
def shell(iid, cmd):
    cid = ssm.send_command(InstanceIds=[iid], DocumentName="AWS-RunShellScript", Parameters={"commands": [cmd], "executionTimeout": ["50"]})["Command"]["CommandId"]
    for _ in range(20):
        time.sleep(3)
        try: r = ssm.get_command_invocation(CommandId=cid, InstanceId=iid)
        except ssm.exceptions.InvocationDoesNotExist: continue
        if r["Status"] not in ("Pending", "InProgress", "Delayed"): return r["Status"], r["StandardOutputContent"] + r["StandardErrorContent"]
    raise SystemExit("Timed out: command")
worker, queue = svc(W), svc(Q)
assert worker["desiredCount"] == 1 and queue["desiredCount"] == 0 and not ecs.list_tasks(cluster=C, family=Q)["taskArns"], "unexpected starting point"
iid, = [i["InstanceId"] for r in ec2.describe_instances(Filters=[{"Name": "tag:Name", "Values": [HOST]}, {"Name": "instance-state-name", "Values": ["running"]}])["Reservations"] for i in r["Instances"]]
saved = shell(iid, "set -e; P=/opt/amaris-staging/broker-runtime-v1; test -e $P/data-20261223; du -sm $P/data-20261223 | cut -f1")
say("SAVED COPY, MB", *saved)
assert saved[0] == "Success"
try:
    ecs.update_service(cluster=C, service=W, desiredCount=0)
    wait(W, 36, lambda s: s["runningCount"] == s["pendingCount"] == 0)
    say("job worker paused")
    # Same task as version 1, with the image that is in the registry now.
    old = ecs.describe_task_definition(taskDefinition=Q + ":1")["taskDefinition"]
    new = {k: v for k, v in old.items() if k in ecs.meta.service_model.operation_model("RegisterTaskDefinition").input_shape.members}
    box = new["containerDefinitions"][0]
    box["image"] = box["image"].split("@")[0] + "@" + os.environ["VALKEY_DIGEST"]
    target = ecs.register_task_definition(**new)["taskDefinition"]["taskDefinitionArn"]
    ecs.update_service(cluster=C, service=Q, taskDefinition=target, desiredCount=1)
    wait(Q, 24, lambda s: s["runningCount"] == 1)
    time.sleep(15)
    assert svc(Q)["runningCount"] == 1, "the queue did not stay up"
except BaseException:
    if svc(Q):
        say("EVENTS", [e["message"][:200] for e in svc(Q)["events"][:4]])
        say("LOG", *shell(iid, "docker ps -a | grep -i valkey | awk '{print $1}' | head -1 | xargs -r docker logs --tail 15 2>&1 | cut -c1-200"))
        ecs.update_service(cluster=C, service=Q, desiredCount=0)
    ecs.update_service(cluster=C, service=W, desiredCount=1)
    raise
say("queue is running as a service")
COUNT = ENV.split("from amaris_cms import celery_admin")[0] + '''
import json,collections
with app.connection_for_read(connect_timeout=5) as c:
    r=c.default_channel.client
    s=lambda v: v.decode() if isinstance(v,bytes) else v
    for k in r.scan_iter(count=500):
        t=s(r.type(k)); k=s(k)
        if t=="list":
            n=collections.Counter()
            for m in r.lrange(k,0,5000):
                try: n[json.loads(m)["headers"].get("task")]+=1
                except Exception: n["?"]+=1
            print("OUT list",k,r.llen(k),dict(n))
        elif k.startswith("unacked"): print("OUT",k,t,r.hlen(k) if t=="hash" else r.zcard(k) if t=="zset" else "")
print("OUT counted")
'''
run("amaris-web-staging-stateless", "backend", COUNT)
say("DONE; the job worker is still paused")
