"""TEMPORARY: let staging's job worker write booking-emails/ in the private personnel bucket, wait for the copies, then check them."""
import json, time, boto3
R, NAME = "eu-north-1", "AmarisStagingBookingEmailCopiesS3"
ecs, iam, s3 = (boto3.client(n, region_name=R) for n in ("ecs", "iam", "s3"))
s = ecs.describe_services(cluster="amaris-ecs-staging", services=["amaris-staging-singleton-jobs"])["services"][0]
t = ecs.describe_task_definition(taskDefinition=s["taskDefinition"])["taskDefinition"]
role = t["taskRoleArn"].split("/")[-1]; assert role == "amaris-staging-celery-xray", "unexpected role"
b = next(e["value"] for c in t["containerDefinitions"] if c["name"] == "celery-worker" for e in c["environment"] if e["name"] == "AMARIS_TUTOR_PERSONNEL_S3_BUCKET")
iam.put_role_policy(RoleName=role, PolicyName=NAME, PolicyDocument=json.dumps({"Version": "2012-10-17", "Statement": [{"Sid": "BookingEmailCopiesOnly", "Effect": "Allow", "Action": ["s3:GetObject", "s3:PutObject"], "Resource": f"arn:aws:s3:::{b}/booking-emails/*", "Condition": {"Bool": {"aws:SecureTransport": "true"}}}]}))
print("ALLOWED", flush=True)
for _ in range(16):
    rows = s3.list_objects_v2(Bucket=b, Prefix="booking-emails/").get("Contents", [])
    if len(rows) >= 6: break
    time.sleep(10)
print("COPIES", len(rows), sorted(x["Key"].rsplit("-", 1)[-1] for x in rows), "encrypted", {s3.head_object(Bucket=b, Key=x["Key"]).get("ServerSideEncryption") for x in rows}, "smallest", min((x["Size"] for x in rows), default=0))
assert len(rows) >= 6
