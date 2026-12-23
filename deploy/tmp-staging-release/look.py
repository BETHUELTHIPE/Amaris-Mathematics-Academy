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

WEB = ENV.split("from amaris_cms.celery import app")[0] + """
from django.apps import apps
from django.db import connection
from django.db.models import Count, F, Q
from django.utils import timezone
g=lambda n: apps.get_model("content",n)
O=g("NotificationOutbox"); print("OUT outbox",list(O.objects.values_list("status").annotate(Count("pk"))))
B=g("LiveClassBooking"); c=B.objects.filter(status="confirmed",gateway_verified_at__isnull=False,paid_at__isnull=False)
print("OUT bookings by status",list(B.objects.order_by().values_list("status").annotate(Count("pk"))))
print("OUT confirmed bookings missing an email",c.filter(Q(confirmation_sent_at=None)|Q(tutor_confirmation_sent_at=None)|Q(admin_confirmation_sent_at=None)).count(),"future confirmed without reminder",c.filter(slot__starts_at__gt=timezone.now(),reminder_sent_at=None).count())
V=g("VideoRequest"); print("OUT videos",list(V.objects.order_by().values_list("status").annotate(Count("pk"),Count("confirmation_sent_at"),Count("ready_notification_sent_at"),Count("position_one_sent_at"))))
A=g("TutorApplication"); print("OUT tutor applications",A.objects.count(),"without ack",A.objects.filter(acknowledgement_sent_at=None).count(),"without admin notice",A.objects.filter(admin_notice_sent_at=None).count(), list(A.objects.values_list("status",flat=True)))
for n in ("TutorPayout","TutorPersonnelRecord","ContactEnquiry"): print("OUT",n,g(n).objects.count())
P_=g("Payment"); print("OUT payments",list(P_.objects.order_by().values_list("status").annotate(Count("pk"))))
"""
run("amaris-web-staging-stateless", "backend", WEB)
td = ecs.describe_task_definition(taskDefinition="amaris-staging-valkey-recovery")["taskDefinition"]
say("QUEUE TASK", td["revision"], td["networkMode"], [(c["image"].split("/")[-1], c.get("memory"), c.get("memoryReservation"), c["command"] if "command" in c else None) for c in td["containerDefinitions"]], [v["name"] for v in td["volumes"]], [v["host"]["sourcePath"] for v in td["volumes"]])
for st in ("RUNNING", "STOPPED"): say("QUEUE", st, len(ecs.list_tasks(cluster=C, family="amaris-staging-valkey-recovery", desiredStatus=st)["taskArns"]))
names = {i["InstanceId"]: (next((t["Value"] for t in i.get("Tags", []) if t["Key"] == "Name"), "?"), i["State"]["Name"], i.get("PrivateIpAddress"), str(i["LaunchTime"])[:19]) for r in ec2.describe_instances()["Reservations"] for i in r["Instances"]}
for i, (n, st, ip, up) in names.items(): say("EC2", n, st, "since", up)
sh = r"""P=/opt/amaris-staging/broker-runtime-v1; ls -la --time-style=long-iso $P $P/data $P/data/appendonlydir | awk '{print $5,$6,$7,$8}'
IMG=$(docker images --format '{{.Repository}}:{{.Tag}}|{{.Digest}}|{{.ID}}' --digests | grep 344891111a2750f5 | head -1 | cut -d'|' -f3); echo "image present: ${IMG:-no}"
[ -n "$IMG" ] || exit 0
T=$(mktemp -d); trap 'docker rm -f qlook >/dev/null 2>&1; rm -rf "$T"' EXIT
cp -a $P/data "$T/data"; chmod 755 "$T"
docker run -d --name qlook --network none --memory 300m -v "$T/data:/data" --entrypoint valkey-server $IMG --dir /data --appendonly yes --protected-mode no >/dev/null; sleep 4
for db in $(seq 0 15); do for q in $(docker exec qlook valkey-cli -n $db --scan --type list); do echo "db $db list $q $(docker exec qlook valkey-cli -n $db llen "$q")"; docker exec qlook valkey-cli -n $db lrange "$q" 0 400 | grep -oE '"task": *"[^"]+"' | sort | uniq -c; done; n=$(docker exec qlook valkey-cli -n $db hlen unacked); [ "$n" = 0 ] || echo "db $db unacked $n"; done"""
for i, (n, st, ip, up) in names.items():
    if st == "running" and n.startswith("amaris-ecs-staging-private-16"):
        try:
            cid = ssm.send_command(InstanceIds=[i], DocumentName="AWS-RunShellScript", Parameters={"commands": [sh], "executionTimeout": ["60"]})["Command"]["CommandId"]
        except Exception as x:
            say("SSM", n, type(x).__name__); continue
        for _ in range(20):
            time.sleep(3)
            try: r = ssm.get_command_invocation(CommandId=cid, InstanceId=i)
            except ssm.exceptions.InvocationDoesNotExist: continue
            if r["Status"] not in ("Pending", "InProgress", "Delayed"): break
        say("ON", n, r["Status"]); [say("  ", l) for l in (r["StandardOutputContent"] + r["StandardErrorContent"]).splitlines()]
say("DONE")
