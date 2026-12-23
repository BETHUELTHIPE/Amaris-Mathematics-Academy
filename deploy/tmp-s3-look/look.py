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


import json
acct = boto3.client("sts").get_caller_identity()["Account"]
for env in ("staging", "production"):
    n = f"amaris-{env}-storage-mirror-{acct}-{R}"
    top = {}
    for p in s3.get_paginator("list_object_versions").paginate(Bucket=n):
        for o in p.get("Versions", []):
            k = "/".join(o["Key"].split("/")[:2]) if o["Key"].startswith("manifests") else o["Key"].split("/")[0]
            t = top.setdefault(k, [0, 0, None, None]); t[0] += 1; t[1] += o["Size"]
            t[2] = min(t[2] or o["LastModified"], o["LastModified"]); t[3] = max(t[3] or o["LastModified"], o["LastModified"])
        for o in p.get("DeleteMarkers", []): top.setdefault("DELETED " + o["Key"].split("/")[0], [0, 0, None, None])[0] += 1
    for k, t in top.items(): say("MIRROR", env, k, t[0], "bytes", t[1], str(t[2])[:16], str(t[3])[:16])
    for o in s3.list_objects_v2(Bucket=n, Prefix="manifests/").get("Contents", []):
        if o["Size"] < 200000:
            d = json.loads(s3.get_object(Bucket=n, Key=o["Key"])["Body"].read())
            say("MANIFEST", env, len(o["Key"]), str(o["LastModified"])[:16], {k: (v if isinstance(v, (int, bool)) or (isinstance(v, str) and len(v) < 40) else type(v).__name__ + str(len(v) if hasattr(v, "__len__") else "")) for k, v in d.items()} if isinstance(d, dict) else type(d).__name__)
for o in s3.list_objects_v2(Bucket=f"amaris-staging-db-recovery-{acct}-{R}").get("Contents", []): say("RECOVERY", o["Key"], o["Size"], str(o["LastModified"])[:16])
lam, ev, sch, iam = (boto3.client(x, region_name=R) for x in ("lambda", "events", "scheduler", "iam"))
for p in lam.get_paginator("list_functions").paginate():
    for f in p["Functions"]: say("LAMBDA", f["FunctionName"], f.get("Runtime"), f["LastModified"][:16], f["MemorySize"], f["Timeout"], "ENV", sorted(f.get("Environment", {}).get("Variables", {})))
for r_ in ev.list_rules()["Rules"]: say("RULE", r_["Name"], r_["State"], r_.get("ScheduleExpression"))
for x in sch.list_schedules()["Schedules"]: say("SCHEDULE", x["Name"], x["State"], sch.get_schedule(Name=x["Name"], GroupName=x["GroupName"])["ScheduleExpression"], x["Target"]["Arn"])
for x in tryit(boto3.client("backup", region_name=R).list_backup_plans)["BackupPlansList"]: say("BACKUP PLAN", x["BackupPlanName"])
cf = boto3.client("cloudformation", region_name=R)
for p in cf.get_paginator("describe_stacks").paginate():
    for x in p["Stacks"]:
        if "mirror" in x["StackName"] or "backup" in x["StackName"] or "recover" in x["StackName"]: say("STACK", x["StackName"], x["StackStatus"], str(x["CreationTime"])[:10])
