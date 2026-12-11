"""Read-only inventory of existing media. No bucket listing and no object contents."""
import json
import re
import shlex
import time
from pathlib import Path

import boto3

REGION="eu-north-1"
ACCOUNT="110156539003"
BUCKET=f"amaris-mathematics-academy-media-stage-{ACCOUNT}-{REGION}"
CLUSTER="amaris-ecs-staging"
SERVICE="amaris-web-staging-stateless"
assert boto3.client("sts").get_caller_identity()["Account"]==ACCOUNT
e=boto3.client("ecs"); s=boto3.client("s3"); ssm=boto3.client("ssm")
assert not s.get_bucket_policy_status(Bucket=BUCKET)["PolicyStatus"]["IsPublic"]
assert all(s.get_public_access_block(Bucket=BUCKET)["PublicAccessBlockConfiguration"].values())
assert s.get_bucket_versioning(Bucket=BUCKET)["Status"]=="Enabled"
w=e.describe_services(cluster=CLUSTER,services=[SERVICE])["services"][0]
assert w["runningCount"]==w["desiredCount"]==2 and not w["pendingCount"]
tasks=e.describe_tasks(cluster=CLUSTER,tasks=e.list_tasks(cluster=CLUSTER,serviceName=SERVICE,desiredStatus="RUNNING")["taskArns"])["tasks"]
assert len(tasks)==2 and all(t["taskDefinitionArn"]==w["taskDefinition"] and t["healthStatus"]=="HEALTHY" for t in tasks)
target=tasks[0]
td=e.describe_task_definition(taskDefinition=target["taskDefinitionArn"])["taskDefinition"]
assert td["family"]=="amaris-ecs-staging-alb-web" and td["revision"]>=46
assert td["taskRoleArn"]==f"arn:aws:iam::{ACCOUNT}:role/amaris-staging-course-media-MediaTaskRole-H5dYl9GFCupC"
backend=next(c for c in target["containers"] if c["name"]=="backend")
assert backend["imageDigest"]=="sha256:734656cf08b0c1c6a08933c4fce68333570113583f9c2972587a1edd35d74903"
host=e.describe_container_instances(cluster=CLUSTER,containerInstances=[target["containerInstanceArn"]])["containerInstances"][0]["ec2InstanceId"]
cid=backend["runtimeId"].split("/")[-1]
assert re.fullmatch(r"i-[0-9a-f]+",host) and re.fullmatch(r"[0-9a-f]{64}",cid)
source=Path(__file__).with_name("staging_announcement_public_fixture.py").read_text()
adopt=source[source.index("def adopt_live_environment():"):source.index("\ndef csrf(")]
query='''
import os
from pathlib import Path
from collections import Counter, defaultdict
import json
import boto3
import django
from django.conf import settings
from django.utils import timezone
adopt_live_environment()
ref="atyhhjwwxgzeurnwayay"
db=settings.DATABASES["default"]
host=str(db["HOST"] or "")
assert db["ENGINE"]=="django.db.backends.postgresql"
assert host==f"db.{ref}.supabase.co" or (host.endswith(".pooler.supabase.com") and str(db["USER"]).endswith("."+ref))
assert settings.ANNOUNCEMENT_AWS_STORAGE_ENABLED
bucket="amaris-mathematics-academy-media-stage-110156539003-eu-north-1"
assert settings.ACADEMY_MEDIA_BUCKET==bucket
ident=boto3.client("sts",region_name="eu-north-1").get_caller_identity()
assert ident["Account"]=="110156539003" and ":assumed-role/amaris-staging-course-media-MediaTaskRole-H5dYl9GFCupC/" in ident["Arn"]
django.setup()
from content.models import Announcement, AnnouncementMedia
s=boto3.client("s3",region_name="eu-north-1")
from botocore.exceptions import ClientError
from django.db.models import Q
now=timezone.now()
live=Announcement.objects.filter(is_published=True).filter(Q(publish_at__isnull=True)|Q(publish_at__lte=now)).filter(Q(expires_at__isnull=True)|Q(expires_at__gt=now))
all_media=AnnouncementMedia.objects.all().exclude(announcement__title__startswith="QA private announcement upload ")
rows=list(all_media.order_by("id").values_list("file","kind","announcement_id")[:151])
assert len(rows)<=150,"audit bounded; do not assert all records verified"
public_ids=set(live.exclude(title__startswith="QA private announcement upload ").values_list("id",flat=True))
stats=defaultdict(Counter)
for key,kind,parent in rows:
    scope=("published" if parent in public_ids else "other")
    for group in ("all",scope):
        stats[group]["records"]+=1
    state="legacy_or_unmapped"
    if key and key.startswith("marketing/announcements/aws-v1/"):
        try:
            obj=s.head_object(Bucket=bucket,Key=key)
            state="aws_s3_versioned_encrypted" if obj.get("VersionId") and obj.get("ServerSideEncryption") in {"AES256","aws:kms","aws:kms:dsse"} and obj["ContentLength"]>0 else "aws_s3_metadata_incomplete"
        except ClientError:
            state="aws_s3_unverified"
    for group in ("all",scope):
        stats[group][state]+=1
        stats[group][kind+"_"+state]+=1
print("ANNOUNCEMENT_S3_EXISTING_READBACK",json.dumps({"published_announcements":len(public_ids),"scopes":stats}),flush=True)
'''
command=shlex.join(["timeout","--kill-after=2","60","docker","exec","-i",cid,"python","-c",adopt+"\n"+query])
ident=ssm.send_command(InstanceIds=[host],DocumentName="AWS-RunShellScript",
   Parameters={"commands":[command],"executionTimeout":["65"]},TimeoutSeconds=80,
   Comment="Read-only scoped staging announcement file metadata audit")["Command"]["CommandId"]
for _ in range(43):
    try: result=ssm.get_command_invocation(CommandId=ident,InstanceId=host)
    except ssm.exceptions.InvocationDoesNotExist:
        time.sleep(2); continue
    if result["Status"] not in {"Pending","InProgress","Delayed"}: break
    time.sleep(2)
assert result["Status"]=="Success","staging attachment inventory did not complete"
answer,=[line for line in result["StandardOutputContent"].splitlines() if line.startswith("ANNOUNCEMENT_S3_EXISTING_READBACK ")]
print(answer,flush=True)
