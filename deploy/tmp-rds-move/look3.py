"""TEMPORARY, look-only: how staging's website and job workers load their database settings. Prints no hosts, accounts or values."""
import base64, json, re, time, concurrent.futures as cf
import boto3
R, C = "eu-north-1", "amaris-ecs-staging"
ecs, ssm, iam = (boto3.client(n, region_name=R) for n in ("ecs", "ssm", "iam"))
clean = lambda s: re.sub(r"postgres(ql)?://\S+", "DBURL", re.sub(r"[\w.-]+\.(?:amazonaws|supabase)\.com?", "NAME", re.sub(r"\b\d{12}\b", "ACCOUNT", re.sub(r"\b\d+\.\d+\.\d+\.\d+\b", "IP", str(s)))))
say = lambda *a: print("LOOK", *map(clean, a), flush=True)
hosts = {h["containerInstanceArn"]: h["ec2InstanceId"] for h in ecs.describe_container_instances(cluster=C, containerInstances=ecs.list_container_instances(cluster=C)["containerInstanceArns"])["containerInstances"]}
IN = r'''
import os,re,json
from pathlib import Path
from urllib.parse import urlsplit
best=None
for p in Path("/proc").iterdir():
    if p.name.isdecimal() and int(p.name)!=os.getpid():
        try:
            c=(p/"cmdline").read_bytes()
            if b"gunicorn" in c or b"celery" in c:
                e=dict(x.split(b"=",1) for x in (p/"environ").read_bytes().split(b"\0") if b"=" in x)
                if b"DATABASE_URL" in e and (best is None or int(p.name)<best[0]): best=(int(p.name),e,os.readlink(p/"cwd"))
        except OSError: pass
_,e,cwd=best; e={k.decode():v.decode(errors="replace") for k,v in e.items()}
h=lambda k: (lambda u:(u.scheme,"supabase" if "supabase" in (u.hostname or "") else "rds" if "rds.amazonaws" in (u.hostname or "") else "other",u.port,u.path if "sqlite" in u.scheme else "",bool(u.query)))(urlsplit(e.get(k,""))) if e.get(k) else "unset"
print("OUT main",h("DATABASE_URL"),"assistant",h("AMARIS_ASSISTANT_DATABASE_URL"),"history",h("CELERY_HISTORY_DATABASE_URL"),"airflow charts",h("AIRFLOW_DASHBOARD_DATABASE_URL"))
print("OUT flags",{k:e.get(k,"unset") for k in ("SUPABASE_DATABASE_REQUIRED","DATABASE_SSL_REQUIRED","DATABASE_SCHEMA","DATABASE_CONN_MAX_AGE","WEB_CONCURRENCY","DJANGO_DEBUG","SUPABASE_PROJECT_REF","AWS_RDS_DATABASE_HOST")if k!="SUPABASE_PROJECT_REF"},"project ref set",bool(e.get("SUPABASE_PROJECT_REF")))
f=Path(cwd)/"amaris_cms/database_policy.py"; print("OUT knows RDS",f.exists() and "rds_host" in f.read_text(), "history CA file",e.get("CELERY_HISTORY_CA_FILE","unset"))
import subprocess; print("OUT uses of project ref", subprocess.run("grep -rlE 'SUPABASE_PROJECT_REF|supabase.co' --include=*.py . | grep -v /test | head -20 | tr '\n' ' '",shell=True,cwd=cwd,capture_output=True,text=True).stdout)
'''
def inside(t, box):
    c = next(x for x in t["containers"] if x["name"] == box); i = hosts[t["containerInstanceArn"]]
    b = base64.b64encode(IN.encode()).decode()
    cid = ssm.send_command(InstanceIds=[i], DocumentName="AWS-RunShellScript", Parameters={"commands": [f"printf '%s' {b} | base64 -d | timeout 30 docker exec -i {c['runtimeId']} python - 2>&1 | grep -E '^OUT|Error' | cut -c1-1200"], "executionTimeout": ["40"]})["Command"]["CommandId"]
    for _ in range(15):
        time.sleep(2)
        try: r = ssm.get_command_invocation(CommandId=cid, InstanceId=i)
        except ssm.exceptions.InvocationDoesNotExist: continue
        if r["Status"] not in ("Pending", "InProgress", "Delayed"): return r["StandardOutputContent"] or r["Status"]
    return "timed out"
def one(a):
    s, box = a; out = []
    svc = ecs.describe_services(cluster=C, services=[s])["services"][0]
    td = ecs.describe_task_definition(taskDefinition=svc["taskDefinition"])["taskDefinition"]
    out.append(("SERVICE", s, svc["taskDefinition"].split("/")[-1], (svc["desiredCount"], svc["runningCount"]), "strategy", svc["deploymentConfiguration"].get("strategy"), svc["deploymentConfiguration"].get("maximumPercent"), "execution role", td.get("executionRoleArn", "").split("/")[-1]))
    for c in td["containerDefinitions"]:
        out.append(("  BOX", c["name"], c["image"].split("@")[-1][:20], "entry", c.get("entryPoint"), "command", json.dumps(c.get("command"))[:1800]))
        out.append(("  SECRETS", c["name"], [x["name"] for x in c.get("secrets", [])], "db url env", [("sqlite" if "sqlite" in e["value"] else "other") for e in c.get("environment", []) if e["name"] == "DATABASE_URL"]))
    ts = ecs.describe_tasks(cluster=C, tasks=ecs.list_tasks(cluster=C, serviceName=s)["taskArns"])["tasks"]
    for l in inside(ts[0], box).splitlines(): out.append(("  IN", box, l))
    return out, td.get("executionRoleArn", "").split("/")[-1]
with cf.ThreadPoolExecutor(3) as ex:
    res = list(ex.map(one, (("amaris-web-staging-stateless", "backend"), ("amaris-staging-singleton-jobs", "celery-worker"), ("amaris-staging-school-upload-worker", "backend"))))
for out, _ in res:
    for l in out: say(*l)
for role in {r for _, r in res}:
    for n in iam.list_role_policies(RoleName=role)["PolicyNames"]:
        for st in iam.get_role_policy(RoleName=role, PolicyName=n)["PolicyDocument"]["Statement"]:
            if "ssm" in json.dumps(st): say("ROLE", role, n, [x.split("parameter")[-1] for x in ([st["Resource"]] if isinstance(st["Resource"], str) else st["Resource"])])
p = ssm.describe_parameters(ParameterFilters=[{"Key": "Name", "Values": ["/amaris/aws-staging/backend"]}])["Parameters"][0]
say("PARAMETER", p["Type"], p["Tier"], p.get("KeyId"), p["Version"], len(ssm.get_parameter(Name=p["Name"], WithDecryption=True)["Parameter"]["Value"]))
sts = boto3.client("ecs", region_name=R)
s = ecs.describe_services(cluster=C, services=["amaris-web-staging-stateless"])["services"][0]
g = s["networkConfiguration"]["awsvpcConfiguration"]["securityGroups"]; say("website groups allowed into RDS", any(x["GroupId"] in g for sg in boto3.client("ec2", region_name=R).describe_security_groups(Filters=[{"Name": "group-name", "Values": ["amaris-staging-rds-secondary"]}])["SecurityGroups"] for p_ in sg["IpPermissions"] for x in p_["UserIdGroupPairs"]))
