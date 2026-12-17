import json, re, subprocess, time

def aws(*args):
    p=subprocess.run(["aws",*args,"--region","eu-north-1","--output","json"],capture_output=True,text=True,timeout=25)
    return json.loads(p.stdout) if not p.returncode else None

owner="110156539003"
assert aws("sts","get-caller-identity")["Account"] == owner
cluster="amaris-ecs-staging"
svc="amaris-web-staging-stateless"
state,=aws("ecs","describe-services","--cluster",cluster,"--services",svc)["services"]
assert state["taskDefinition"].endswith(":15") and state["runningCount"]==2 and state["pendingCount"]==0
tasks=aws("ecs","list-tasks","--cluster",cluster,"--service-name",svc)["taskArns"]
live=aws("ecs","describe-tasks","--cluster",cluster,"--tasks",*tasks)["tasks"]
assert len(live)==2 and all(t["healthStatus"]=="HEALTHY" and t["taskDefinitionArn"]==state["taskDefinition"] for t in live)
selected=sorted(live,key=lambda t:t["taskArn"])[0]
backend,=[c for c in selected["containers"] if c["name"]=="backend"]
host,=aws("ecs","describe-container-instances","--cluster",cluster,"--container-instances",selected["containerInstanceArn"])["containerInstances"]
host=host["ec2InstanceId"]
cid=backend["runtimeId"]
assert re.fullmatch(r"i-[0-9a-f]{8,17}",host) and re.fullmatch(r"[0-9a-f]{64}",cid)
role=aws("ecs","describe-task-definition","--task-definition",state["taskDefinition"])["taskDefinition"]["taskRoleArn"]
role_name=role.rsplit("/",1)[-1]
assert re.fullmatch(r"[A-Za-z0-9_+=,.@-]+",role_name)
source="docker exec -i "+cid+""" python - <<'PYREMOTE'
import os,re
env=dict(os.environ)
for line in env.get("AMARIS_RUNTIME_ENV","").splitlines():
    k,sep,v=line.partition("=")
    if sep: env.setdefault(k,v)
bucket=env["ACADEMY_MEDIA_BUCKET"]
assert re.fullmatch(r"amaris[a-z0-9.-]*stag(?:ing)?[a-z0-9.-]+",bucket)
print(bucket)
PYREMOTE
"""
cmd=aws("ssm","send-command","--instance-ids",host,"--document-name","AWS-RunShellScript",
        "--timeout-seconds","35","--comment","Read private staging storage destination only",
        "--parameters",json.dumps({"commands":[source],"executionTimeout":["22"]}))
assert cmd
for _ in range(20):
    time.sleep(2)
    final=aws("ssm","get-command-invocation","--command-id",cmd["Command"]["CommandId"],"--instance-id",host)
    if final and final["Status"] not in ("Pending","InProgress","Delayed"):
        break
assert final and final["Status"]=="Success"
bucket=final["StandardOutputContent"].strip()
assert re.fullmatch(r"amaris[a-z0-9.-]*stag(?:ing)?[a-z0-9.-]+",bucket)
args=("--bucket",bucket,"--expected-bucket-owner",owner)
assert aws("s3api","get-bucket-location",*args)["LocationConstraint"]=="eu-north-1"
blocks=aws("s3api","get-public-access-block",*args)["PublicAccessBlockConfiguration"]
assert len(blocks)==4 and all(blocks.values())
assert aws("s3api","get-bucket-policy-status",*args)["PolicyStatus"]["IsPublic"] is False
assert aws("s3api","get-bucket-versioning",*args)["Status"]=="Enabled"
assert aws("s3api","get-bucket-encryption",*args)["ServerSideEncryptionConfiguration"]["Rules"]
# Require this runner's exact-version cleanup visibility before testing.
synthetic_key="tutor-library/v1/6e34e411a98d4a7eb151d83d9fa58c9c.txt"
versions=aws("s3api","list-object-versions",*args,"--prefix",synthetic_key)
assert versions is not None and not versions.get("Versions") and not versions.get("DeleteMarkers")
from pathlib import Path
import os
out=Path(os.environ["RUNNER_TEMP"])/"tutor-library-target.json"
out.write_text(json.dumps({"bucket":bucket,"host":host,"container":cid,"role":role_name,"synthetic_key":synthetic_key}))
out.chmod(0o600)
print("Stockholm ECS role and private/versioned/encrypted S3 destination verified.")
