"""TEMPORARY, look-only: why does the task page not hear from the worker? Prints no hosts, accounts or values."""
import base64, re, time
import boto3
R, C = "eu-north-1", "amaris-ecs-staging"
ecs, ssm, ec2 = (boto3.client(n, region_name=R) for n in ("ecs", "ssm", "ec2"))
clean = lambda s: re.sub(r"arn:aws\S+/", "", re.sub(r"\b\d{12}\b", "ACCOUNT", re.sub(r"\b\d+\.\d+\.\d+\.\d+\b", "IP", re.sub(r"\bi-[0-9a-f]+", "HOST", str(s)))))
say = lambda *a: print("LOOK", *map(clean, a), flush=True)
hosts = {h["containerInstanceArn"]: h["ec2InstanceId"] for h in ecs.describe_container_instances(cluster=C, containerInstances=ecs.list_container_instances(cluster=C)["containerInstanceArns"])["containerInstances"]}
def run(svc, box, code, py="python -"):
    for t in ecs.describe_tasks(cluster=C, tasks=ecs.list_tasks(cluster=C, serviceName=svc)["taskArns"] or ["none"])["tasks"][:1]:
        c = next(x for x in t["containers"] if x["name"] == box)
        b = base64.b64encode(code.encode()).decode()
        cid = ssm.send_command(InstanceIds=[hosts[t["containerInstanceArn"]]], DocumentName="AWS-RunShellScript", Parameters={"commands": [f"printf '%s' {b} | base64 -d | timeout 50 docker exec -i {c['runtimeId']} {py} 2>&1 | grep -E '^OUT|^IPIS|Error' | cut -c1-1500"], "executionTimeout": ["60"]})["Command"]["CommandId"]
        for _ in range(20):
            time.sleep(3)
            try: r = ssm.get_command_invocation(CommandId=cid, InstanceId=hosts[t["containerInstanceArn"]])
            except ssm.exceptions.InvocationDoesNotExist: continue
            if r["Status"] not in ("Pending", "InProgress", "Delayed"): break
        say("IN", svc, "started", str(t.get("startedAt"))[:19], r["Status"])
        for l in r["StandardOutputContent"].splitlines():
            if l.startswith("IPIS"):
                hit = [(n, st) for n, st, ip, _ in ((next((x["Value"] for x in i.get("Tags", []) if x["Key"] == "Name"), "?"), i["State"]["Name"], [a["PrivateIpAddress"] for e in i.get("NetworkInterfaces", []) for a in e["PrivateIpAddresses"]], 0) for r_ in ec2.describe_instances()["Reservations"] for i in r_["Instances"]) if l[5:].strip() in ip]
                say("  broker address belongs to", hit or "no EC2 server")
            else: say("  ", l)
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

WEB = ENV.split("from amaris_cms import celery_admin")[0] + """
import socket,ssl
from urllib.parse import urlsplit
u=urlsplit(app.conf.broker_url)
try:
    ip=socket.gethostbyname(u.hostname); print("OUT broker",u.scheme,"port",u.port,"db",u.path,"private",ip.startswith(("10.","172.","192.168.")))
    print("IPIS",ip)
    s=socket.create_connection((ip,u.port),4); print("OUT tcp connected")
except Exception as x: print("OUT tcp",type(x).__name__,getattr(x,"errno",None))
try: app.connection_for_read(connect_timeout=3).ensure_connection(max_retries=1); print("OUT broker ok")
except Exception as x: print("OUT broker error",type(x.__cause__ or x).__name__,str(x.__cause__ or x)[:200].replace(u.password or "~","***"))
"""
run("amaris-web-staging-stateless", "backend", WEB)
names = {i["InstanceId"]: (next((t["Value"] for t in i.get("Tags", []) if t["Key"] == "Name"), "?"), i["State"]["Name"], i.get("PrivateIpAddress"), str(i["LaunchTime"])[:19]) for r in ec2.describe_instances()["Reservations"] for i in r["Instances"]}
for i, (n, st, ip, up) in names.items(): say("EC2", n, st, "since", up)
sh = """docker ps -a --format '{{.Names}} | {{.Image}} | {{.Status}}' | sed -E 's/[0-9]{12}\\.dkr[^/]*\\///' | grep -iE 'valkey|redis|broker' ; for c in $(docker ps -a --format '{{.Names}}' | grep -iE 'valkey|redis'); do docker inspect -f 'restart={{.HostConfig.RestartPolicy.Name}} exit={{.State.ExitCode}} finished={{.State.FinishedAt}} oom={{.State.OOMKilled}}' $c; docker logs --tail 6 $c 2>&1 | cut -c1-200; done; systemctl list-units --all --no-legend | grep -iE 'valkey|redis' ; ss -ltn | grep -E ':63[0-9]+' | wc -l; uptime"""
for i, (n, st, ip, up) in names.items():
    if st == "running" and n.startswith("amaris-ecs-staging-private-16"):
        try:
            cid = ssm.send_command(InstanceIds=[i], DocumentName="AWS-RunShellScript", Parameters={"commands": [sh], "executionTimeout": ["40"]})["Command"]["CommandId"]
        except Exception as x:
            say("SSM", n, type(x).__name__); continue
        for _ in range(12):
            time.sleep(3)
            try: r = ssm.get_command_invocation(CommandId=cid, InstanceId=i)
            except ssm.exceptions.InvocationDoesNotExist: continue
            if r["Status"] not in ("Pending", "InProgress", "Delayed"): break
        say("ON", n, r["Status"]); [say("  ", l) for l in (r["StandardOutputContent"] + r["StandardErrorContent"]).splitlines()]
say("DONE")
