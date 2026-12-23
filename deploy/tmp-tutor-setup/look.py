"""TEMPORARY, look only: what the AI Tutor's staging setup still needs. Prints no names, hosts or values."""
import sys
import boto3
sys.path.insert(0, "scripts")
from resolve_staging_curriculum_bucket import resolve, parameter, STUDENT_PARAM
from botocore.exceptions import ClientError
R = "eu-north-1"
aws = lambda n: boto3.client(n, region_name=R)
s3, ssm, ecs, iam, sm = (aws(n) for n in ("s3", "ssm", "ecs", "iam", "secretsmanager"))
student = parameter(ssm, STUDENT_PARAM)
bucket = None
try:
    bucket, how = resolve()
    print("CURRICULUM bucket found by", how, "| same as student bucket", bucket == student)
    print("CURRICULUM versioning", s3.get_bucket_versioning(Bucket=bucket).get("Status"))
    keys = s3.list_objects_v2(Bucket=bucket, Prefix="curriculum/v1/caps/grade-10/mathematics/en/")
    print("CURRICULUM grade 10 files", keys["KeyCount"], sorted({o["Key"].split("/")[6] for o in keys.get("Contents", [])}))
except Exception as x:
    print("CURRICULUM not resolved", type(x).__name__, str(x).replace(bucket or "~~", "BUCKET")[:120])
td = ecs.describe_services(cluster="amaris-ecs-staging", services=["amaris-web-staging-stateless"])["services"][0]["taskDefinition"]
t = ecs.describe_task_definition(taskDefinition=td)["taskDefinition"]
print("TASK", td.rsplit("/", 1)[1])
back, = [c for c in t["containerDefinitions"] if c["name"] == "backend"]
print("TASK tutor settings", sorted(e["name"] for e in back.get("environment", []) + back.get("secrets", []) if "TUTOR" in e["name"] or "CURRICULUM" in e["name"]))
def clean(v):
    v = str(v)
    for a, b in ((bucket, "CURRICULUM_BUCKET"), (student, "STUDENT_BUCKET"), ("110156539003", "ACCOUNT")):
        if a:
            v = v.replace(a, b)
    return v
for label in ("taskRoleArn", "executionRoleArn"):
    role = t[label].rsplit("/", 1)[1]
    docs = [iam.get_role_policy(RoleName=role, PolicyName=n)["PolicyDocument"] for n in iam.list_role_policies(RoleName=role)["PolicyNames"]]
    for p in iam.list_attached_role_policies(RoleName=role)["AttachedPolicies"]:
        v = iam.get_policy(PolicyArn=p["PolicyArn"])["Policy"]["DefaultVersionId"]
        docs.append(iam.get_policy_version(PolicyArn=p["PolicyArn"], VersionId=v)["PolicyVersion"]["Document"])
    for d in docs:
        for s in d["Statement"] if isinstance(d["Statement"], list) else [d["Statement"]]:
            text = clean(s.get("Resource"))
            if any(w in text for w in ("CURRICULUM_BUCKET", "STUDENT_BUCKET", "math-tutor", "'*'")) or text == "*":
                print("ROLE", label, s["Effect"], s.get("Action"), text[:600])
for name in ("openai", "anthropic"):
    try:
        sm.describe_secret(SecretId=f"amaris/staging/math-tutor/{name}-api-key"); print("SECRET", name, "exists")
    except ClientError as x:
        print("SECRET", name, x.response["Error"]["Code"])
try:
    print("LIFECYCLE", clean(s3.get_bucket_lifecycle_configuration(Bucket=student)["Rules"]))
except ClientError as x:
    print("LIFECYCLE", x.response["Error"]["Code"])
