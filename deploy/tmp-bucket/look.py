"""TEMPORARY, look-only: how private and durable the Tutor's staging storage is. Prints yes/no only."""
import json, boto3
from botocore.exceptions import ClientError
c = lambda n: boto3.client(n, region_name="eu-north-1")
s3, ssm, ecs, iam = c("s3"), c("ssm"), c("ecs"), c("iam")
say = lambda *a: print("BKT", *a, flush=True)
b = ssm.get_parameter(Name="/amaris/staging/math-tutor/s3-bucket", WithDecryption=True)["Parameter"]["Value"].strip()
def t(name, f):
    try: say(name, f())
    except ClientError as e: say(name, "none:", e.response["Error"]["Code"])
t("region", lambda: s3.get_bucket_location(Bucket=b)["LocationConstraint"])
t("public access blocked", lambda: all(s3.get_public_access_block(Bucket=b)["PublicAccessBlockConfiguration"].values()))
t("encryption", lambda: s3.get_bucket_encryption(Bucket=b)["ServerSideEncryptionConfiguration"]["Rules"][0]["ApplyServerSideEncryptionByDefault"]["SSEAlgorithm"])
t("versioning", lambda: s3.get_bucket_versioning(Bucket=b).get("Status"))
t("tls only policy", lambda: "aws:SecureTransport" in s3.get_bucket_policy(Bucket=b)["Policy"])
t("lifecycle", lambda: [{"status": r["Status"], "prefix": r.get("Filter", {}).get("Prefix", r.get("Prefix")), "keys": sorted(k for k in r if k not in ("ID", "Filter", "Status", "Prefix")), "days": r.get("Expiration", {}).get("Days"), "nc": r.get("NoncurrentVersionExpiration", {}).get("NoncurrentDays")} for r in s3.get_bucket_lifecycle_configuration(Bucket=b)["Rules"]])
t("files in students/math-tutor", lambda: s3.list_objects_v2(Bucket=b, Prefix="students/math-tutor/")["KeyCount"])
arn = ecs.describe_services(cluster="amaris-ecs-staging", services=["amaris-web-staging-stateless"])["services"][0]["taskDefinition"]
role = ecs.describe_task_definition(taskDefinition=arn)["taskDefinition"].get("taskRoleArn", "")
say("website role set", bool(role))
r = role.split("/")[-1]; docs = []
for n in iam.list_role_policies(RoleName=r)["PolicyNames"]: docs.append(iam.get_role_policy(RoleName=r, PolicyName=n)["PolicyDocument"])
for p in iam.list_attached_role_policies(RoleName=r)["AttachedPolicies"]:
    v = iam.get_policy(PolicyArn=p["PolicyArn"])["Policy"]["DefaultVersionId"]; docs.append(iam.get_policy_version(PolicyArn=p["PolicyArn"], VersionId=v)["PolicyVersion"]["Document"])
L = lambda x: x if isinstance(x, list) else [x]
for d in docs:
    for s in L(d["Statement"]):
        res = [x for x in L(s.get("Resource", [])) if b in x or x == "*"]
        acts = [a for a in L(s.get("Action", [])) if a.startswith("s3") or a == "*"]
        if res and acts: say("role", s["Effect"], acts, [x.split(":::")[-1].replace(b, "BUCKET") for x in res])
