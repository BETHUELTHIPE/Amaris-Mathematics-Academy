"""TEMPORARY, look-only: may the staging job worker write booking-emails/ to the private bucket? Prints no names of accounts or buckets."""
import json, re, boto3
R = "eu-north-1"; ecs, iam, s3 = (boto3.client(n, region_name=R) for n in ("ecs", "iam", "s3"))
def td(s): return ecs.describe_task_definition(taskDefinition=ecs.describe_services(cluster="amaris-ecs-staging", services=[s])["services"][0]["taskDefinition"])["taskDefinition"]
for s in ("amaris-staging-singleton-jobs", "amaris-web-staging-stateless"):
    t = td(s); role = t["taskRoleArn"].split("/")[-1]
    env = {e["name"]: e["value"] for c in t["containerDefinitions"] if c["name"] in ("backend", "celery-worker") for e in c["environment"]}
    b = env["AMARIS_TUTOR_PERSONNEL_S3_BUCKET"]
    hide = lambda x: re.sub(r"\d{12}", "ACCOUNT", json.dumps(x).replace(b, "PERSONNEL"))
    print("ROLE", s, role)
    for n in iam.list_role_policies(RoleName=role)["PolicyNames"]:
        print("  POLICY", n, hide([x for x in iam.get_role_policy(RoleName=role, PolicyName=n)["PolicyDocument"]["Statement"] if "s3:" in json.dumps(x)])[:1500])
    print("  ATTACHED", [p["PolicyName"] for p in iam.list_attached_role_policies(RoleName=role)["AttachedPolicies"]])
    for a in ("PutObject", "GetObject"):
        r = iam.simulate_principal_policy(PolicySourceArn=t["taskRoleArn"], ActionNames=["s3:" + a], ResourceArns=[f"arn:aws:s3:::{b}/booking-emails/x.eml"])["EvaluationResults"][0]; print("  CAN", a, r["EvalDecision"])
try: print("BUCKETPOLICY", hide(json.loads(s3.get_bucket_policy(Bucket=b)["Policy"]))[:1500])
except Exception as e: print("BUCKETPOLICY", type(e).__name__)
print("BUCKETENC", hide(s3.get_bucket_encryption(Bucket=b)["ServerSideEncryptionConfiguration"]), s3.get_public_access_block(Bucket=b)["PublicAccessBlockConfiguration"])
