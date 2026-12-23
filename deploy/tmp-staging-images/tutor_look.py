"""TEMPORARY, look-only: which AI Tutor settings, keys and buckets staging has. Prints yes/no only."""
import json, os, boto3
from botocore.exceptions import ClientError
R, C = "eu-north-1", "amaris-ecs-staging"
c = lambda n: boto3.client(n, region_name=R)
ecs, ssm, sm = c("ecs"), c("ssm"), c("secretsmanager")
say = lambda *a: print("TUT", *a, flush=True)
say("GitHub staging secret AMARIS_MATH_TUTOR_API_KEY:", bool(os.environ.get("K1")), "OPENAI_API_KEY:", bool(os.environ.get("K2")))
try: v = sm.get_secret_value(SecretId="amaris/staging/math-tutor/openai-api-key"); say("AWS secret for the Tutor key: present, last changed", str(sm.describe_secret(SecretId=v["ARN"]).get("LastChangedDate"))[:10])
except ClientError as e: say("AWS secret for the Tutor key:", e.response["Error"]["Code"])
def has(name):
    try: return bool(ssm.get_parameter(Name=name, WithDecryption=True)["Parameter"]["Value"].strip())
    except ClientError as e: return e.response["Error"]["Code"]
for n in ("/amaris/staging/math-tutor/curriculum-bucket", "/amaris/staging/math-tutor/s3-bucket"): say("setting", n, has(n))
names = [p["Name"] for pg in ssm.get_paginator("describe_parameters").paginate() for p in pg["Parameters"]]
say("related settings", sorted(n for n in names if any(w in n.lower() for w in ("tutor", "openai", "curric")))[:40])
td = ecs.describe_task_definition(taskDefinition=ecs.describe_services(cluster=C, services=["amaris-web-staging-stateless"])["services"][0]["taskDefinition"])["taskDefinition"]
b = next(x for x in td["containerDefinitions"] if x["name"] == "backend")
say("website settings", sorted(e["name"] for e in b["environment"] + b["secrets"] if any(w in e["name"] for w in ("MATH", "OPENAI", "TUTOR"))))
env = next((e["valueFrom"] for e in b["secrets"] if e["name"] == "AMARIS_RUNTIME_ENV"), None)
if env:
    try: txt = ssm.get_parameter(Name=env.split(":parameter")[-1] if ":parameter" in env else env, WithDecryption=True)["Parameter"]["Value"]; say("in the shared settings file:", sorted(l.split("=")[0] for l in txt.splitlines() if any(w in l.split("=")[0] for w in ("MATH", "OPENAI"))))
    except Exception as e: say("shared settings file", type(e).__name__)
s3 = c("s3"); acct = c("sts").get_caller_identity()["Account"]
b1 = f"amaris-mathematics-academy-media-stage-{acct}-{R}"
bs = [x["Name"] for x in s3.list_buckets()["Buckets"] if "amaris" in x["Name"] and "stag" in x["Name"]]
say("staging buckets", len(bs), "kinds", sorted(x.replace(acct, "N") for x in bs))
for x in bs:
    n = {"manifest": 0, "candidate": 0, "textbook": 0, "topics": 0, "tutor": 0}; tot = 0
    for pre in ("curriculum/", "students/math-tutor/"):
        for pg in s3.get_paginator("list_objects_v2").paginate(Bucket=x, Prefix=pre):
            for o in pg.get("Contents", []):
                k = o["Key"]; tot += 1
                n["manifest"] += k.endswith("manifest.json"); n["candidate"] += "candidate" in k; n["textbook"] += "/textbooks/" in k; n["topics"] += "/topics/" in k; n["tutor"] += k.startswith("students/math")
    if tot: say("bucket", bs.index(x), "files", tot, n)
