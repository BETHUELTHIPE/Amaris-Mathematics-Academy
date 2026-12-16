import base64
import json
import pathlib
import re
import time

import boto3
from botocore.exceptions import ClientError

account = "110156539003"
region = "eu-north-1"
cluster = "amaris-ecs-staging"
service = "amaris-web-staging-stateless"
task_suffix = "amaris-staging-admin-native-monitoring-full-candidate:11"
digest = "sha256:b650505f9ea9cf011d0b988d65297710767508ad346bba0742d7e0265737bdd3"

def require(check):
    if not check:
        raise SystemExit("Expected healthy staging baseline not verified")

require(boto3.client("sts",region_name=region).get_caller_identity()["Account"] == account)
ecs = boto3.client("ecs",region_name=region)
ssm = boto3.client("ssm",region_name=region)
svc, = ecs.describe_services(cluster=cluster,services=[service])["services"]
td = svc["taskDefinition"]
require(td.endswith("/"+task_suffix) and (svc["desiredCount"],svc["runningCount"],svc["pendingCount"]) == (2,2,0)
        and len(svc["deployments"]) == 1)
tasks = ecs.describe_tasks(cluster=cluster,tasks=ecs.list_tasks(cluster=cluster,serviceName=service)["taskArns"])["tasks"]
require(len(tasks) == 2 and all(t["taskDefinitionArn"] == td and t["healthStatus"] == "HEALTHY" for t in tasks))
task = tasks[0]
container, = [c for c in task["containers"] if c["name"]=="backend"]
cid=container["runtimeId"]
require(container["imageDigest"]==digest and re.fullmatch(r"[a-f0-9]{64}",cid))
host, = ecs.describe_container_instances(cluster=cluster,containerInstances=[task["containerInstanceArn"]])["containerInstances"]
instance = host["ec2InstanceId"]
require(host["agentConnected"] and re.fullmatch(r"i-[a-f0-9]+",instance))
source=pathlib.Path("deploy/student-grade-stage/staging_runtime_env.py").read_text() + """
try:
    import django
    inherit_staging_gunicorn()
    django.setup()
    from django.db import connection, transaction
    from content.models import Enrollment
    from content.library_models import LibraryResource
    from content.services.course_entitlement import verified_course_purchase
    with transaction.atomic():
        with connection.cursor() as cursor:
            cursor.execute("SET TRANSACTION READ ONLY")
            cursor.execute("SET LOCAL statement_timeout = '8s'")
        paid = Enrollment.objects.filter(verified_course_purchase(),
                status__in=(Enrollment.Status.ACTIVE, Enrollment.Status.COMPLETED)).count()
        published = LibraryResource.objects.filter(is_published=True, sharing_permitted=True).count()
    print(f"GRADE_PREFLIGHT paid_enrollments={paid} legacy_published_resources={published}", flush=True)
except Exception as exc:
    raise SystemExit("Grade access aggregate preflight failed: " + type(exc).__name__) from None
"""
payload=base64.b64encode(source.encode()).decode("ascii")
cmd=f"printf '%s' {payload} | base64 -d | timeout --kill-after=2 24 docker exec -i {cid} python -"
req=ssm.send_command(InstanceIds=[instance],DocumentName="AWS-RunShellScript",TimeoutSeconds=40,
        Parameters={"commands":[cmd],"executionTimeout":["32"]},Comment="Read counts only for the staging grade release")["Command"]["CommandId"]
for _ in range(24):
    try:
        result=ssm.get_command_invocation(CommandId=req,InstanceId=instance)
    except ClientError as exc:
        if exc.response["Error"]["Code"]!="InvocationDoesNotExist": raise
        time.sleep(3)
        continue
    status=result["Status"]
    if status in ("Pending","InProgress","Delayed"):
        time.sleep(3)
        continue
    out=result.get("StandardOutputContent","").strip()
    if status!="Success" or not re.fullmatch(r"GRADE_PREFLIGHT paid_enrollments=\d+ legacy_published_resources=\d+",out):
        raise SystemExit("Staging aggregate preflight did not return verified counts: "+status)
    print(out)
    break
else:
    raise SystemExit("Staging aggregate preflight timed out")
