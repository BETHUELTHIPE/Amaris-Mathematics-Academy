import os, re, shlex, time
from pathlib import Path
import boto3
from botocore.exceptions import ClientError

session=boto3.Session(region_name="eu-north-1")
assert session.client("sts").get_caller_identity()["Account"]=="110156539003"
ecs=session.client("ecs")
cluster="amaris-ecs-staging"
web="amaris-web-staging-stateless"
services=ecs.describe_services(cluster=cluster,services=[web,"amaris-staging-singleton-jobs"])["services"]
assert len(services)==2
for svc in services:
    print("STAGING_SERVICE",svc["serviceName"],svc["taskDefinition"].rsplit("/",1)[-1],svc["runningCount"], "PENDING",svc["pendingCount"],flush=True)
    assert svc["runningCount"]==svc["desiredCount"] and not svc["pendingCount"] and svc["status"]=="ACTIVE"
s=next(x for x in services if x["serviceName"]==web)
assert s["runningCount"]==2
tasks=ecs.describe_tasks(cluster=cluster,tasks=ecs.list_tasks(cluster=cluster,serviceName=web,desiredStatus="RUNNING")["taskArns"])["tasks"]
assert len(tasks)==2
ssm=session.client("ssm")
code=Path("ops/qa/zoom_booking_tracker_probe.py").read_text()
for i,task in enumerate(tasks):
    assert task["taskDefinitionArn"]==s["taskDefinition"]
    backend,=[c for c in task["containers"] if c["name"]=="backend"]
    assert backend["imageDigest"]=="sha256:ce28a7b176e2858e2919ceed5690ccda30990236d0591d59d87348779994071c", "Unexpected live backend digest; no synthetic fixture action"
    instance,=ecs.describe_container_instances(cluster=cluster,containerInstances=[task["containerInstanceArn"]])["containerInstances"]
    host=instance["ec2InstanceId"]
    container=backend["runtimeId"].split("/")[-1]
    assert re.fullmatch(r"i-[0-9a-f]{17}",host)
    assert re.fullmatch(r"[0-9a-f]{64}",container)
    args=["timeout","--kill-after=3","70","docker","exec","-e",f"QA_READ_ONLY={int(i>0)}",container,"python","-c",code]
    command=ssm.send_command(InstanceIds=[host],DocumentName="AWS-RunShellScript",Comment="Amaris transactional booking and attendance QA only",TimeoutSeconds=80,Parameters={"commands":[shlex.join(args)],"executionTimeout":["74"]})["Command"]["CommandId"]
    for _ in range(38):
        time.sleep(2)
        try:
            result=ssm.get_command_invocation(CommandId=command,InstanceId=host)
        except ClientError as exc:
            if exc.response["Error"]["Code"]=="InvocationDoesNotExist":
                continue
            raise
        if result["Status"] not in {"Pending","InProgress","Delayed"}:
            break
    else:
        ssm.cancel_command(CommandId=command,InstanceIds=[host])
        raise RuntimeError("Runtime QA command timed out")
    print("REPLICA",i,"STATUS",result["Status"],flush=True)
    for line in result.get("StandardOutputContent","").splitlines():
        if line.startswith(("PASS_","STAGE_PROVIDER_MODE","UPCOMING_ZOOM_","RECORDED_ZOOM_","ZOOM_SCHEDULING_")):
            print(line,flush=True)
    if result["Status"]!="Success":
        err=result.get("StandardErrorContent","")
        for line in err.splitlines():
            if line.startswith(("AssertionError","django.db.utils.")):
                print(line.split(":",1)[0]+": "+(line.rsplit(": ",1)[-1] if line.startswith("AssertionError: ") and len(line)<140 else "runtime check failed"),flush=True)
        raise RuntimeError("Runtime staging probe failed safely")
print("PASS_BOTH_STAGING_REPLICAS_MATCH",flush=True)
