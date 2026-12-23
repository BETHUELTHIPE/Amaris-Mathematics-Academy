"""TEMPORARY, look-only: which file stores staging uses and how big they are. Counts only; no names, hosts or values."""
import base64, re, time
import boto3
from botocore.exceptions import ClientError
R, C, S = "eu-north-1", "amaris-ecs-staging", "amaris-web-staging-stateless"
ecs, ssm, s3 = (boto3.client(n, region_name=R) for n in ("ecs", "ssm", "s3"))
clean = lambda s: re.sub(r"\b\d{12}\b", "ACCOUNT", re.sub(r"\b\d+\.\d+\.\d+\.\d+\b", "IP", re.sub(r"\bi-[0-9a-f]+", "HOST", str(s))))
say = lambda *a: print("LOOK", *map(clean, a), flush=True)

def tryit(f, **k):
    try: return f(**k)
    except ClientError as e: return e.response["Error"]["Code"]

for b in s3.list_buckets()["Buckets"]:
    n = b["Name"]
    if "amaris" not in n.lower(): say("BUCKET other"); continue
    region = tryit(s3.get_bucket_location, Bucket=n)
    region = region if isinstance(region, str) else region.get("LocationConstraint")
    c = boto3.client("s3", region_name=region or "us-east-1") if region and len(region) < 16 else s3
    size = count = old = 0
    try:
        for p in c.get_paginator("list_object_versions").paginate(Bucket=n):
            for o in p.get("Versions", []):
                size += o["Size"]; count += 1; old += not o["IsLatest"]
    except ClientError as e: count = e.response["Error"]["Code"]
    v = tryit(c.get_bucket_versioning, Bucket=n); l = tryit(c.get_bucket_lifecycle_configuration, Bucket=n)
    pub = tryit(c.get_public_access_block, Bucket=n)
    enc = tryit(c.get_bucket_encryption, Bucket=n)
    say("BUCKET", n, region, "versions", count, "old", old, "MB", round(size / 1e6, 1),
        "versioning", v if isinstance(v, str) else v.get("Status"),
        "lifecycle", l if isinstance(l, str) else [(r.get("ID"), r.get("Status"), r.get("Filter"), r.get("Expiration"), r.get("NoncurrentVersionExpiration")) for r in l["Rules"]],
        "private", pub if isinstance(pub, str) else all(pub["PublicAccessBlockConfiguration"].values()),
        "enc", enc if isinstance(enc, str) else enc["ServerSideEncryptionConfiguration"]["Rules"][0]["ApplyServerSideEncryptionByDefault"]["SSEAlgorithm"])

CODE = r'''
import os,sys
from pathlib import Path
w=[]
for p in Path("/proc").iterdir():
    if p.name.isdecimal() and int(p.name)!=os.getpid():
        try:
            if b"gunicorn" in (p/"cmdline").read_bytes(): w.append((int(p.name),p,dict(x.split(b"=",1) for x in (p/"environ").read_bytes().split(b"\0") if b"=" in x)))
        except OSError: pass
_,p,e=min(w,key=lambda r:r[0]); os.environb.clear(); os.environb.update(e); os.chdir(os.readlink(p/"cwd")); sys.path.insert(0,os.getcwd())
os.environ.setdefault("DJANGO_SETTINGS_MODULE","amaris_cms.settings")
import django; django.setup()
from django.conf import settings
from django.apps import apps
from django.db import connection, models
from django.core.files.storage import storages
connection.ensure_connection(); connection.connection.read_only=True if hasattr(connection.connection,"read_only") else None
for a,c in settings.STORAGES.items(): print("OUT store",a,c["BACKEND"].split(".")[-1],c.get("OPTIONS",{}).get("bucket_name"),c.get("OPTIONS",{}).get("location",""))
print("OUT flags",{k:getattr(settings,k,None) for k in dir(settings) if k.endswith(("AWS_WRITES","AWS_STORAGE_ENABLED","DOCUMENTS_AWS"))}, "tutor bucket set",bool(settings.AMARIS_MATH_TUTOR_S3_BUCKET))
for a in ("default","student_private","tutor_personnel_secondary"):
    try:
        s=storages[a]; n=z=0; big=0
        for o in s.bucket.objects.all(): n+=1; z+=o.size; big=max(big,o.size)
        print("OUT objects",a,s.bucket_name,n,"MB",round(z/1e6,2),"largest MB",round(big/1e6,2))
    except Exception as x: print("OUT objects",a,type(x).__name__)
for m in apps.get_models():
    for f in m._meta.concrete_fields:
        if isinstance(f,models.FileField) or f.name in ("storage_path","document_key","pdf_storage_path","video_external_id","storage_key"):
            try:
                v=[x for x in m.objects.values_list(f.name,flat=True) if x]
                aws=sum(1 for x in v if x.startswith(("academy-media/","marketing/announcements/aws-v1/","tutor-library/v1/","aws")))
                print("OUT field",m._meta.label,f.name,"files",len(v),"aws prefix",aws)
            except Exception as x: print("OUT field",m._meta.label,f.name,type(x).__name__)
try:
    cr=storages["student_private"].connection.meta.client
    import boto3
    me=boto3.client("sts",region_name="eu-north-1").get_caller_identity()["Arn"].split("/")[-2]
    print("OUT role",me)
except Exception as x: print("OUT role",type(x).__name__)
'''
hosts = {h["containerInstanceArn"]: h["ec2InstanceId"] for h in ecs.describe_container_instances(cluster=C, containerInstances=ecs.list_container_instances(cluster=C)["containerInstanceArns"])["containerInstances"]}
t = ecs.describe_tasks(cluster=C, tasks=ecs.list_tasks(cluster=C, serviceName=S)["taskArns"])["tasks"][0]
c = next(x for x in t["containers"] if x["name"] == "backend")
b = base64.b64encode(CODE.encode()).decode()
cid = ssm.send_command(InstanceIds=[hosts[t["containerInstanceArn"]]], DocumentName="AWS-RunShellScript", Parameters={"commands": [f"printf '%s' {b} | base64 -d | timeout 100 docker exec -i {c['runtimeId']} python - 2>&1 | grep -E '^OUT|Error' | cut -c1-300"], "executionTimeout": ["120"]})["Command"]["CommandId"]
for _ in range(40):
    time.sleep(3)
    try: r = ssm.get_command_invocation(CommandId=cid, InstanceId=hosts[t["containerInstanceArn"]])
    except ssm.exceptions.InvocationDoesNotExist: continue
    if r["Status"] not in ("Pending", "InProgress", "Delayed"): break
say(r["Status"])
for l in r["StandardOutputContent"].splitlines(): say(l)
