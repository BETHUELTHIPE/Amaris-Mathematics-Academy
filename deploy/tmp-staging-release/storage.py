"""TEMPORARY: add the 1 GB upload permissions and clean-up rules to staging's private media storage. Nothing already allowed may be lost."""
import json, re, time, boto3

R, STACK = "eu-north-1", "amaris-staging-course-media"
cf, iam, s3 = (boto3.client(n, region_name=R) for n in ("cloudformation", "iam", "s3"))
stack = cf.describe_stacks(StackName=STACK)["Stacks"][0]
out = {o["OutputKey"]: o["OutputValue"] for o in stack["Outputs"]}
bucket, role = out["BucketName"], out["TaskRoleArn"].split("/")[-1]
assert stack["StackStatus"] in ("CREATE_COMPLETE", "UPDATE_COMPLETE", "UPDATE_ROLLBACK_COMPLETE")


def allowed():
    docs = {n: iam.get_role_policy(RoleName=role, PolicyName=n)["PolicyDocument"]["Statement"] for n in iam.list_role_policies(RoleName=role)["PolicyNames"]}
    return {(n, json.dumps(s, sort_keys=True)) for n, rows in docs.items() for s in rows}


before, cors = allowed(), s3.get_bucket_cors(Bucket=bucket)["CORSRules"]
name = f"one-gb-uploads-{int(time.time())}"
cf.create_change_set(StackName=STACK, ChangeSetName=name, TemplateBody=open("deploy/aws/course-media/staging.yml").read(), Capabilities=["CAPABILITY_IAM"],
                     Parameters=[{"ParameterKey": p["ParameterKey"], "UsePreviousValue": True} for p in stack["Parameters"]], Tags=stack["Tags"])
cf.get_waiter("change_set_create_complete").wait(StackName=STACK, ChangeSetName=name, WaiterConfig={"Delay": 3, "MaxAttempts": 40})
changes = [c["ResourceChange"] for c in cf.describe_change_set(StackName=STACK, ChangeSetName=name)["Changes"]]
print("CHANGES", [(c["Action"], c["LogicalResourceId"], c.get("Replacement")) for c in changes], flush=True)
assert all(c["Action"] == "Modify" and c["Replacement"] == "False" for c in changes), "more than an in-place change"
cf.execute_change_set(StackName=STACK, ChangeSetName=name)
cf.get_waiter("stack_update_complete").wait(StackName=STACK, WaiterConfig={"Delay": 5, "MaxAttempts": 100})
after = allowed()
lost = before - after
print("LOST", [n for n, _ in lost], "ADDED", [json.loads(s)["Action"] for _, s in after - before], flush=True)
for n in {n for n, _ in lost if n != "PrivateAcademyMedia"}:
    iam.put_role_policy(RoleName=role, PolicyName=n, PolicyDocument=json.dumps({"Version": "2012-10-17", "Statement": [json.loads(s) for m, s in before if m == n]}))
    print("PUT BACK", n, flush=True)
assert not before - allowed(), "a permission was lost"
assert s3.get_bucket_cors(Bucket=bucket)["CORSRules"] == cors
rules = s3.get_bucket_lifecycle_configuration(Bucket=bucket)["Rules"]
print("RULES", re.sub(r"\d{12}", "ACCOUNT", json.dumps(rules)))
assert len(rules) == 2 and all(r["Status"] == "Enabled" and "academy-media/uploads/" in json.dumps(r) for r in rules)
print("STORAGE_OK")
