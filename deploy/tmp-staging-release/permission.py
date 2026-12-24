"""TEMPORARY: let the staging website save and read class videos in their own private folder. Adds one policy, changes no other."""
import json, os, boto3
R, NAME = "eu-north-1", "AmarisStagingClassRecordingsS3"
ecs, iam = (boto3.client(n, region_name=R) for n in ("ecs", "iam"))
svc = ecs.describe_services(cluster="amaris-ecs-staging", services=["amaris-web-staging-stateless"])["services"][0]
role = ecs.describe_task_definition(taskDefinition=svc["taskDefinition"])["taskDefinition"]["taskRoleArn"].split("/")[-1]
held = iam.list_role_policies(RoleName=role)["PolicyNames"]
print("ROLE", role, "own policies", held, "already there", NAME in held, flush=True)
iam.put_role_policy(RoleName=role, PolicyName=NAME, PolicyDocument=json.dumps({"Version": "2012-10-17", "Statement": [{
    "Sid": "ClassRecordingsOnly", "Effect": "Allow", "Action": ["s3:GetObject", "s3:PutObject"],
    "Resource": "arn:aws:s3:::amaris-staging-class-recordings-110156539003/live-class-recordings/*",
    "Condition": {"Bool": {"aws:SecureTransport": "true"}}}]}))
assert set(iam.list_role_policies(RoleName=role)["PolicyNames"]) == set(held) | {NAME}
open(os.environ["GITHUB_OUTPUT"], "a").write(f"role={role}\n")
print("ALLOWED")
