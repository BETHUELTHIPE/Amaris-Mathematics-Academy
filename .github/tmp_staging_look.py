"""TEMPORARY, look-only: describe staging without printing hosts, accounts or values."""
import base64, re, time
import boto3
R, C = "eu-north-1", "amaris-ecs-staging"
aws = lambda n: boto3.client(n, region_name=R)
ecs, ec2, ssm, ecr, rds = map(aws, ("ecs", "ec2", "ssm", "ecr", "rds"))
clean = lambda s: re.sub(r"\b\d{12}\b", "ACCOUNT", re.sub(r"\b\d+\.\d+\.\d+\.\d+\b", "IP", str(s)))
say = lambda *a: print("LOOK", *map(clean, a), flush=True)
tail = lambda arn: arn.rsplit("/", 1)[-1]
names = [a for p in ecs.get_paginator("list_services").paginate(cluster=C) for a in p["serviceArns"]]
hosts = {h["containerInstanceArn"]: h for h in ecs.describe_container_instances(cluster=C, containerInstances=ecs.list_container_instances(cluster=C)["containerInstanceArns"])["containerInstances"]}
ids = {i["InstanceId"]: next((t["Value"] for t in i.get("Tags", []) if t["Key"] == "Name"), "?") for r in ec2.describe_instances(InstanceIds=[h["ec2InstanceId"] for h in hosts.values()])["Reservations"] for i in r["Instances"]}
for h in hosts.values():
    f = {r["name"]: r.get("integerValue") for r in h["remainingResources"]}
    say("HOST", ids[h["ec2InstanceId"]], h["status"], h["agentConnected"], "tasks", h["runningTasksCount"], "free cpu", f.get("CPU"), "mem", f.get("MEMORY"), [a["value"] for a in h["attributes"] if a["name"] in ("ecs.instance-type", "ecs.cpu-architecture")])
target = None
for k in range(0, len(names), 10):
    for s in ecs.describe_services(cluster=C, services=names[k:k + 10])["services"]:
        td = ecs.describe_task_definition(taskDefinition=s["taskDefinition"])["taskDefinition"]
        cfg = s.get("deploymentConfiguration", {})
        say("SERVICE", s["serviceName"], tail(s["taskDefinition"]), "want", s["desiredCount"], "run", s["runningCount"], cfg.get("strategy"), cfg.get("minimumHealthyPercent"), cfg.get("maximumPercent"), "hooks", [(h.get("targetType"), h.get("lifecycleStages")) for h in cfg.get("lifecycleHooks", [])], "place", [p["type"] for p in s.get("placementConstraints", [])], [p for p in s.get("placementStrategy", [])])
        for c in td["containerDefinitions"]:
            say("  BOX", c["name"], c["image"].split("/")[-1], "cpu", c.get("cpu"), "mem", c.get("memory"), "res", c.get("memoryReservation"), "cmd", " ".join(c.get("command", []))[:90])
            say("    NAMES", sorted(e["name"] for e in c.get("environment", [])), "SECRETS", sorted(e["name"] for e in c.get("secrets", [])))
        if s["serviceName"] == "amaris-web-staging-stateless":
            for t in ecs.describe_tasks(cluster=C, tasks=ecs.list_tasks(cluster=C, serviceName=s["serviceName"])["taskArns"])["tasks"]:
                say("  TASK", t.get("healthStatus"), t["startedAt"], ids[hosts[t["containerInstanceArn"]]["ec2InstanceId"]])
                target = target or (hosts[t["containerInstanceArn"]]["ec2InstanceId"], next(c["runtimeId"] for c in t["containers"] if c["name"] == "backend"))
for d in rds.describe_db_instances()["DBInstances"]:
    say("RDS", d["DBInstanceIdentifier"], d["DBInstanceStatus"], d["EngineVersion"], "latest restorable", d.get("LatestRestorableTime"))
INSIDE = r'''
import os
from pathlib import Path
w=[]
for p in Path("/proc").iterdir():
    if not p.name.isdecimal() or int(p.name)==os.getpid(): continue
    try:
        if b"gunicorn" in (p/"cmdline").read_bytes():
            w.append((int(p.name),p,dict(x.split(b"=",1) for x in (p/"environ").read_bytes().split(b"\0") if b"=" in x)))
    except OSError: pass
_,p,e=min(w); os.environb.clear(); os.environb.update(e); os.chdir(os.readlink(p/"cwd"))
import sys; sys.path.insert(0,os.getcwd())
os.environ.setdefault("DJANGO_SETTINGS_MODULE","amaris_cms.settings")
import django; django.setup()
from django.conf import settings
from django.db import connection,transaction
h=settings.DATABASES["default"]["HOST"]
print("DBKIND","rds" if h.endswith("rds.amazonaws.com") else "supabase" if "supabase" in h else "other", "PORT",settings.DATABASES["default"].get("PORT"))
for k,v in sorted(os.environ.items()):
    if v.lower() in ("true","false"): print("FLAG",k,v)
    if "PAYSTACK" in k or "PAYFAST" in k: print("PAY",k,"test" if "test" in v.lower() or "sandbox" in v.lower() else "live" if "live" in v.lower() else "set" if v else "empty")
print("EMAIL",settings.EMAIL_BACKEND)
print("APPS",[a for a in settings.INSTALLED_APPS if not a.startswith("django")])
with transaction.atomic():
    with connection.cursor() as c:
        c.execute("SET TRANSACTION READ ONLY"); c.execute("SET LOCAL statement_timeout='10s'")
        c.execute("select app,name from django_migrations where app not in ('admin','auth','contenttypes','sessions') order by app,name")
        rows=c.fetchall(); print("APPLIED",[a+"."+n for a,n in rows if a!="content" or n[:4]>="0019"])
        c.execute("select relname,n_live_tup from pg_stat_user_tables where schemaname=current_schema() order by 1")
        t=c.fetchall(); print("TABLES",len(t),[(a,b) for a,b in t if b])
        c.execute("select pg_size_pretty(pg_database_size(current_database())), current_setting('server_version')"); print("SIZE",c.fetchone())
'''
b = base64.b64encode(INSIDE.encode()).decode()
host, box = target
assert re.fullmatch(r"[a-f0-9]{64}", box)
cid = ssm.send_command(InstanceIds=[host], DocumentName="AWS-RunShellScript", Parameters={"commands": [f"printf '%s' {b} | base64 -d | timeout 40 docker exec -i {box} python - 2>&1 | grep -E '^(DBKIND|FLAG|PAY|EMAIL|APPS|APPLIED|TABLES|SIZE|[A-Za-z.]*Error)' | cut -c1-6000"], "executionTimeout": ["60"]})["Command"]["CommandId"]
for _ in range(20):
    time.sleep(4)
    try: r = ssm.get_command_invocation(CommandId=cid, InstanceId=host)
    except ssm.exceptions.InvocationDoesNotExist: continue
    if r["Status"] not in ("Pending", "InProgress", "Delayed"): break
for line in r["StandardOutputContent"].splitlines(): say("IN", line)
say("DONE", r["Status"])
