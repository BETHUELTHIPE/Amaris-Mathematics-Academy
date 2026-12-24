"""TEMPORARY, look-only: is staging ready for 1 GB uploads? Prints no account numbers, bucket names or values."""
import json, re, time, boto3

R, C, STACK = "eu-north-1", "amaris-ecs-staging", "amaris-staging-course-media"
ecs, iam, s3, cf, alb = (boto3.client(n, region_name=R) for n in ("ecs", "iam", "s3", "cloudformation", "elbv2"))
stack = cf.describe_stacks(StackName=STACK)["Stacks"][0]
out = {o["OutputKey"]: o["OutputValue"] for o in stack["Outputs"]}
bucket = out["BucketName"]
hide = lambda x: re.sub(r"\d{12}", "ACCOUNT", json.dumps(x, default=str).replace(bucket, "MEDIA"))
print("STACK", stack["StackStatus"], hide(stack.get("Parameters")))
for name in ("amaris-web-staging-stateless", "amaris-staging-singleton-jobs"):
    s = ecs.describe_services(cluster=C, services=[name])["services"][0]
    t = ecs.describe_task_definition(taskDefinition=s["taskDefinition"])["taskDefinition"]
    role = t["taskRoleArn"]
    print("SERVICE", name, s["taskDefinition"].split(":")[-1], "role", role.split("/")[-1], "is the stack's role:", role == out["TaskRoleArn"])
    for c in t["containerDefinitions"]:
        env = {e["name"]: e["value"] for e in c.get("environment", [])}
        print("  ", c["name"], c["image"].split("@")[-1][:80], "media bucket is the stack's:", env.get("ACADEMY_MEDIA_BUCKET") == bucket,
              "names:", sorted(k for k in env if re.search("DIRECT|MEDIA|PUBLIC_SITE|GUNICORN|WEB_CONC", k)), {k: v for k, v in env.items() if k.startswith("GUNICORN") or k == "WEB_CONCURRENCY"})
    r = role.split("/")[-1]
    for n in iam.list_role_policies(RoleName=r)["PolicyNames"]:
        doc = iam.get_role_policy(RoleName=r, PolicyName=n)["PolicyDocument"]
        rows = [x for x in doc["Statement"] if bucket in json.dumps(x)]
        if rows:
            print("   POLICY", n, hide(rows)[:1500])
    print("   ATTACHED", [p["PolicyName"] for p in iam.list_attached_role_policies(RoleName=r)["AttachedPolicies"]])
print("CORS", hide(s3.get_bucket_cors(Bucket=bucket)["CORSRules"]))
try:
    print("LIFECYCLE", hide(s3.get_bucket_lifecycle_configuration(Bucket=bucket)["Rules"]))
except s3.exceptions.ClientError as e:
    print("LIFECYCLE", e.response["Error"]["Code"])
print("POLICY", hide(json.loads(s3.get_bucket_policy(Bucket=bucket)["Policy"])))
for lb in alb.describe_load_balancers()["LoadBalancers"]:
    at = {a["Key"]: a["Value"] for a in alb.describe_load_balancer_attributes(LoadBalancerArn=lb["LoadBalancerArn"])["Attributes"]}
    print("BALANCER", lb["LoadBalancerName"], at.get("idle_timeout.timeout_seconds"))
# What the stack update would change. The change set is deleted, never run.
body, name = open("deploy/aws/course-media/staging.yml").read(), f"look-{int(time.time())}"
cf.create_change_set(StackName=STACK, ChangeSetName=name, TemplateBody=body, Capabilities=["CAPABILITY_IAM"],
                     Parameters=[{"ParameterKey": p["ParameterKey"], "UsePreviousValue": True} for p in stack.get("Parameters", [])],
                     Tags=stack.get("Tags", []))
for _ in range(30):
    time.sleep(3)
    d = cf.describe_change_set(StackName=STACK, ChangeSetName=name)
    if d["Status"] not in ("CREATE_PENDING", "CREATE_IN_PROGRESS"):
        break
print("CHANGES", d["Status"], d.get("StatusReason"))
for c in d["Changes"]:
    r = c["ResourceChange"]
    print("  ", r["Action"], r["LogicalResourceId"], "replacement", r.get("Replacement"), [(x["Target"].get("Name"), x["Target"].get("RequiresRecreation")) for x in r["Details"]])
cf.delete_change_set(StackName=STACK, ChangeSetName=name)
