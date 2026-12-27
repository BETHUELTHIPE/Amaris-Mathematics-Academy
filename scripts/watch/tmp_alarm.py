import boto3, sys, json
out=open(sys.argv[1],"w"); P=lambda *a: print(*a,file=out)
ecs=boto3.client("ecs"); iam=boto3.client("iam"); c="amaris-ecs-staging"
defs={}
for s in ("amaris-web-staging-stateless","amaris-staging-singleton-jobs"):
    d=ecs.describe_task_definition(taskDefinition=ecs.describe_services(cluster=c,services=[s])["services"][0]["taskDefinition"])["taskDefinition"]; defs[s]=d
    P("##",s,d["revision"],"taskRole",(d.get("taskRoleArn") or "none").split("/")[-1])
    for b in d["containerDefinitions"]:
        env={e["name"]:e["value"] for e in b.get("environment",[])}
        P(b["name"],"command",json.dumps(b.get("command"))[:300],"| media:",{k:v for k,v in env.items() if "MEDIA" in k or "S3" in k or "BUCKET" in k or "DIRECT" in k})
    if d.get("taskRoleArn"):
        r=d["taskRoleArn"].split("/")[-1]
        for p in iam.list_role_policies(RoleName=r)["PolicyNames"]:
            for st in iam.get_role_policy(RoleName=r,PolicyName=p)["PolicyDocument"]["Statement"]:
                if "s3" in json.dumps(st).lower(): P("  ",p,json.dumps(st)[:700])
        for p in iam.list_attached_role_policies(RoleName=r)["AttachedPolicies"]:
            v=iam.get_policy(PolicyArn=p["PolicyArn"])["Policy"]["DefaultVersionId"]
            for st in iam.get_policy_version(PolicyArn=p["PolicyArn"],VersionId=v)["PolicyVersion"]["Document"]["Statement"]:
                if "s3" in json.dumps(st).lower(): P("  attached",p["PolicyName"],json.dumps(st)[:700])
