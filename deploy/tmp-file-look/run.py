"""TEMPORARY, read-only: is the staging test worksheet really in AWS S3? Prints no bucket names."""
import base64, hashlib, json, time
import boto3
SHA, SIZE, PK = "cd2d4ed45a5c8495f9f63b648d5785e16cf9c002bbb14fb7f20dcb11a116034b", 550, "d1bf7bdc-ec7e-4715-abcc-fcdf8c3e0529"
C, S = "amaris-ecs-staging", "amaris-web-staging-stateless"
ecs, ssm, s3 = (boto3.client(n, region_name="eu-north-1") for n in ("ecs", "ssm", "s3"))
task = ecs.describe_tasks(cluster=C, tasks=ecs.list_tasks(cluster=C, serviceName=S)["taskArns"])["tasks"][0]
box = next(c for c in task["containers"] if c["name"] == "backend")
host = ecs.describe_container_instances(cluster=C, containerInstances=[task["containerInstanceArn"]])["containerInstances"][0]["ec2InstanceId"]
inside = '''
import json, os, sys, hashlib
from pathlib import Path
rows = []
for p in Path("/proc").iterdir():
    if not p.name.isdecimal() or int(p.name) == os.getpid(): continue
    try:
        if b"gunicorn" in (p / "cmdline").read_bytes():
            rows.append((int(p.name), p, dict(x.split(b"=", 1) for x in (p / "environ").read_bytes().split(b"\\0") if b"=" in x)))
    except OSError: continue
_, proc, env = min(rows, key=lambda r: r[0])
os.environb.clear(); os.environb.update(env); os.chdir(os.readlink(proc / "cwd")); sys.path.insert(0, os.getcwd())
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "amaris_cms.settings")
import django; django.setup()
from django.conf import settings
from content.library_models import LibraryResource
r = LibraryResource.objects.get(pk="%s")
data = r.file.open("rb").read()
opt = settings.STORAGES.get("tutor_library_aws", {}).get("OPTIONS", {})
print("LOOK " + json.dumps({"key": r.file.name, "aws_writes": settings.AMARIS_TUTOR_LIBRARY_AWS_WRITES, "bucket": opt.get("bucket_name"), "size": len(data), "sha": hashlib.sha256(data).hexdigest()}))
''' % PK
code = base64.b64encode(inside.encode()).decode()
cmd = f"printf '%s' {code} | base64 -d | timeout 60 docker exec -i {box['runtimeId']} python - 2>&1 | grep -E '^(LOOK|[A-Za-z_.]*(Error|Exception|NotFound|DoesNotExist|Configured))' | tail -1"
cid = ssm.send_command(InstanceIds=[host], DocumentName="AWS-RunShellScript", Parameters={"commands": [cmd], "executionTimeout": ["80"]})["Command"]["CommandId"]
r = {}
for _ in range(25):
    time.sleep(2)
    try: r = ssm.get_command_invocation(CommandId=cid, InstanceId=host)
    except ssm.exceptions.InvocationDoesNotExist: continue
    if r["Status"] not in ("Pending", "InProgress", "Delayed"): break
line = r.get("StandardOutputContent", "").strip()
if not line.startswith("LOOK "): raise SystemExit("inside failed: " + line.split(":")[0][:80])
d = json.loads(line[5:]); key = d["key"]
print("SITE folder:", key.rsplit("/", 1)[0], "| direct S3 writes on:", d["aws_writes"], "| size", d["size"], "| same as original:", d["sha"] == SHA and d["size"] == SIZE)
name = key.rsplit("/", 1)[1]
def check(bucket, k, label):
    o = s3.get_object(Bucket=bucket, Key=k); b = o["Body"].read()
    pub = s3.get_public_access_block(Bucket=bucket)["PublicAccessBlockConfiguration"]
    ver = s3.get_bucket_versioning(Bucket=bucket).get("Status", "off")
    print("S3 FOUND", label, "| size", len(b), "| same as original:", hashlib.sha256(b).hexdigest() == SHA, "| saved", o["LastModified"].isoformat(), "| encrypted:", o.get("ServerSideEncryption"), "| public access blocked:", all(pub.values()), "| versions kept:", ver)
found = False
if d["bucket"]:
    try: check(d["bucket"], key, "site's own library bucket"); found = True
    except s3.exceptions.NoSuchKey: print("S3 not in the site's library bucket")
if not found:
    for b in s3.list_buckets()["Buckets"]:
        if "staging" not in b["Name"]: continue
        n = 0
        try:
            for page in s3.get_paginator("list_objects_v2").paginate(Bucket=b["Name"]):
                for o in page.get("Contents", []):
                    if o["Key"].endswith(name): check(b["Name"], o["Key"], "a staging copy bucket"); found = True
                n += 1
                if n > 40: print("stopped early in one bucket"); break
        except Exception as exc: print("one bucket skipped:", type(exc).__name__)
print("RESULT in S3:", found)
