"""TEMPORARY, read-only: what the staging website needs to save Library files to S3. Prints names of settings and yes/no only."""
import boto3
c = lambda n: boto3.client(n, region_name="eu-north-1")
ecs, iam, s3 = c("ecs"), c("iam"), c("s3")
svc, = ecs.describe_services(cluster="amaris-ecs-staging", services=["amaris-web-staging-stateless"])["services"]
spec = ecs.describe_task_definition(taskDefinition=svc["taskDefinition"])["taskDefinition"]
print("WEBSITE version", spec["revision"], "| running", svc["runningCount"], "of", svc["desiredCount"], "| deployments", len(svc["deployments"]))
role = spec.get("taskRoleArn", "").rsplit("/", 1)[-1]
print("TASK ROLE set", bool(role), "| same as execution role", spec.get("taskRoleArn") == spec.get("executionRoleArn"))
box, = [x for x in spec["containerDefinitions"] if x["name"] == "backend"]
env = {x["name"]: x["value"] for x in box.get("environment", [])}
print("PLAIN SETTINGS", sorted(env)); print("SECRET SETTINGS", sorted(x["name"] for x in box.get("secrets", [])))
print("START SCRIPT reads a settings file:", "AMARIS_RDS_RUNTIME_URL" in str(box["entryPoint"]), "| length", len(box["entryPoint"][-1]))
if role:
    print("POLICIES inline", len(iam.list_role_policies(RoleName=role)["PolicyNames"]), "attached", len(iam.list_attached_role_policies(RoleName=role)["AttachedPolicies"]))
print("LIBRARY BUCKETS already", sum("library" in b["Name"] and "staging" in b["Name"] for b in s3.list_buckets()["Buckets"]))
