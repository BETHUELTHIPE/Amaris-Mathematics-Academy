"""TEMPORARY, look-only: why does the task page not hear from the worker? Prints no hosts, accounts or values."""
import base64, re, time
import boto3
R, C = "eu-north-1", "amaris-ecs-staging"
ecs, ssm, ec2 = (boto3.client(n, region_name=R) for n in ("ecs", "ssm", "ec2"))
clean = lambda s: re.sub(r"arn:aws\S+/", "", re.sub(r"\b\d{12}\b", "ACCOUNT", re.sub(r"\b\d+\.\d+\.\d+\.\d+\b", "IP", re.sub(r"\bi-[0-9a-f]+", "HOST", str(s)))))
say = lambda *a: print("LOOK", *map(clean, a), flush=True)
arns = [a for p in ecs.get_paginator("list_services").paginate(cluster=C) for a in p["serviceArns"]]
for k in range(0, len(arns), 10):
    for s in ecs.describe_services(cluster=C, services=arns[k:k + 10])["services"]:
        if s["desiredCount"]:
            say("SERVICE", s["serviceName"], s["taskDefinition"].split("/")[-1], "want", s["desiredCount"], "run", s["runningCount"], "pending", s["pendingCount"], [(str(e["createdAt"])[:19], e["message"][:160]) for e in s["events"][:3]])
hosts = {h["containerInstanceArn"]: h["ec2InstanceId"] for h in ecs.describe_container_instances(cluster=C, containerInstances=ecs.list_container_instances(cluster=C)["containerInstanceArns"])["containerInstances"]}
def run(svc, box, code, py="python -"):
    for t in ecs.describe_tasks(cluster=C, tasks=ecs.list_tasks(cluster=C, serviceName=svc)["taskArns"] or ["none"])["tasks"][:1]:
        c = next(x for x in t["containers"] if x["name"] == box)
        b = base64.b64encode(code.encode()).decode()
        cid = ssm.send_command(InstanceIds=[hosts[t["containerInstanceArn"]]], DocumentName="AWS-RunShellScript", Parameters={"commands": [f"printf '%s' {b} | base64 -d | timeout 50 docker exec -i {c['runtimeId']} {py} 2>&1 | grep -E '^OUT|Error' | cut -c1-1500"], "executionTimeout": ["60"]})["Command"]["CommandId"]
        for _ in range(20):
            time.sleep(3)
            try: r = ssm.get_command_invocation(CommandId=cid, InstanceId=hosts[t["containerInstanceArn"]])
            except ssm.exceptions.InvocationDoesNotExist: continue
            if r["Status"] not in ("Pending", "InProgress", "Delayed"): break
        say("IN", svc, "started", str(t.get("startedAt"))[:19], r["Status"]); [say("  ", l) for l in r["StandardOutputContent"].splitlines()]
ENV = '''
import os,sys
from pathlib import Path
w=[]
for p in Path("/proc").iterdir():
    if p.name.isdecimal() and int(p.name)!=os.getpid():
        try:
            if b"gunicorn" in (p/"cmdline").read_bytes(): w.append((int(p.name),p,dict(x.split(b"=",1) for x in (p/"environ").read_bytes().split(b"\\0") if b"=" in x)))
        except OSError: pass
_,p,e=min(w,key=lambda r:r[0]); os.environb.clear(); os.environb.update(e); os.chdir(os.readlink(p/"cwd")); sys.path.insert(0,os.getcwd())
os.environ.setdefault("DJANGO_SETTINGS_MODULE","amaris_cms.settings")
import django; django.setup()
from amaris_cms.celery import app
from amaris_cms import celery_admin as a
for i in range(3):
    s=a._snapshot(); print("OUT snapshot",s["status"],s["workers"],s["responded"],"reply timeout",a.REPLY_TIMEOUT)
for t in (2,5):
    try:
        r=app.control.inspect(timeout=t).ping(); print("OUT ping timeout",t,"replies",len(r or {}))
    except Exception as x: print("OUT ping",type(x).__name__)
try:
    with app.connection_for_read() as c:
        ch=c.default_channel; cl=ch.client
        for q in ("notifications","critical","default"): print("OUT queue",q,cl.llen(q))
except Exception as x: print("OUT queue",type(x).__name__)
'''
run("amaris-web-staging-stateless", "backend", ENV)
say("DONE")
