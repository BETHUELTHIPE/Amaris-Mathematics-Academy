"""Capture only the pinned staging application schema; no database credentials leave ECS."""
import base64
import os
import re
import shlex
import time

import boto3
from botocore.exceptions import ClientError
from botocore.config import Config

ACCOUNT = "110156539003"
REGION = "eu-north-1"
BUCKET = f"amaris-staging-db-recovery-{ACCOUNT}-{REGION}"
CLUSTER = "amaris-ecs-staging"
SERVICE = "amaris-web-staging-stateless"
REVISION = "amaris-staging-admin-native-monitoring-full-candidate:20"
BACKEND = "sha256:35eb08b1a683305696bf3d46fbf54aeac32144ab25c9df135aa39e2eb6973ac4"
session = boto3.Session(region_name=REGION)
assert session.client("sts").get_caller_identity()["Account"] == ACCOUNT
ecs = session.client("ecs")
s3 = session.client("s3", endpoint_url=f"https://s3.{REGION}.amazonaws.com",
                    config=Config(signature_version="s3v4", s3={"addressing_style": "virtual"}))
ssm = session.client("ssm")
state = ecs.describe_services(cluster=CLUSTER, services=[SERVICE])["services"][0]
assert state["status"] == "ACTIVE" and state["desiredCount"] == state["runningCount"] == 2 and state["pendingCount"] == 0
assert state["taskDefinition"].endswith("/" + REVISION)
assert len(state["deployments"]) == 1
s3.head_bucket(Bucket=BUCKET, ExpectedBucketOwner=ACCOUNT)
args = {"Bucket": BUCKET, "ExpectedBucketOwner": ACCOUNT}
assert all(s3.get_public_access_block(**args)["PublicAccessBlockConfiguration"].values())
assert s3.get_bucket_versioning(**args)["Status"] == "Enabled"
encryption, = s3.get_bucket_encryption(**args)["ServerSideEncryptionConfiguration"]["Rules"]
sse = encryption["ApplyServerSideEncryptionByDefault"]
algorithm = sse["SSEAlgorithm"]
assert algorithm in ("AES256", "aws:kms")
params = {"ServerSideEncryption": algorithm}
upload_headers = ["-H", "x-amz-server-side-encryption: " + algorithm]
kms_key = sse.get("KMSMasterKeyID")
if algorithm == "aws:kms" and kms_key:
    params["SSEKMSKeyId"] = kms_key
    upload_headers.extend(["-H", "x-amz-server-side-encryption-aws-kms-key-id: " + kms_key])
print("AUDIT_BACKUP_BUCKET_ENCRYPTION_SELECTED", algorithm)
assert s3.get_bucket_ownership_controls(**args)["OwnershipControls"]["Rules"] == [{"ObjectOwnership":"BucketOwnerEnforced"}]
try:
    assert not s3.get_bucket_policy_status(**args)["PolicyStatus"]["IsPublic"]
except ClientError as e:
    if e.response["Error"]["Code"] != "NoSuchBucketPolicy":
        raise
key = f"application/backup-{os.environ['GITHUB_RUN_ID']}-{os.environ['GITHUB_RUN_ATTEMPT']}.dump"
# Short-lived, object-specific write-only URL; never print it. No DB password leaves the live task.
url = s3.generate_presigned_url("put_object", Params={"Bucket": BUCKET, "Key": key,
    "IfNoneMatch": "*", **params}, ExpiresIn=420, HttpMethod="PUT")
tasks = ecs.list_tasks(cluster=CLUSTER, serviceName=SERVICE, desiredStatus="RUNNING")["taskArns"]
assert len(tasks) == 2
task = ecs.describe_tasks(cluster=CLUSTER, tasks=[tasks[0]])["tasks"][0]
assert task["taskDefinitionArn"] == state["taskDefinition"] and task["lastStatus"] == "RUNNING" and task["healthStatus"] == "HEALTHY"
backenddef, = [c for c in task["containers"] if c["name"] == "backend"]
assert backenddef.get("imageDigest") == BACKEND and backenddef.get("lastStatus") == "RUNNING"
host = ecs.describe_container_instances(cluster=CLUSTER, containerInstances=[task["containerInstanceArn"]])["containerInstances"][0]["ec2InstanceId"]
tid = task["taskArn"].rsplit("/",1)[-1]
assert re.fullmatch("[a-f0-9]{32}", tid)
script = r"""set -euo pipefail
umask 077
# Avoid consuming the last disk or memory on an existing web host.
[[ "$(awk '/MemAvailable:/ {print $2}' /proc/meminfo)" -ge 1048576 ]] || { echo 'BLOCKED: host memory headroom is inadequate'; exit 1; }
[[ "$(df -Pk /tmp | awk 'NR==2 {print $4}')" -ge 2097152 ]] || { echo 'BLOCKED: host disk headroom is inadequate'; exit 1; }
ulimit -f 2097152
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
backend=$(docker ps -q --filter label=com.amazonaws.ecs.task-arn=arn:aws:ecs:eu-north-1:110156539003:task/amaris-ecs-staging/""" + tid + """ --filter label=com.amazonaws.ecs.container-name=backend)
[[ "$backend" =~ ^[a-f0-9]{12,64}$ ]]
if ! docker exec -i "$backend" python - > "$work/app.dump" 2>"$work/dump.err" <<'PY'
import os, re, subprocess, sys
from urllib.parse import urlsplit
for line in os.environ.pop("AMARIS_RUNTIME_ENV", "").splitlines():
    k, sep, v = line.partition("=")
    if sep:
        os.environ.setdefault(k,v)
url = urlsplit(os.environ["DATABASE_URL"])
ref = "atyhhjwwxgzeurnwayay"
host = url.hostname or ""
assert url.scheme in ("postgres","postgresql") and url.path == "/postgres"
assert host == "db."+ref+".supabase.co" or (host.endswith(".pooler.supabase.com") and (url.username or "").endswith("."+ref))
schema = os.getenv("DATABASE_SCHEMA","").strip() or "public"
assert re.fullmatch("[A-Za-z_][A-Za-z0-9_]*",schema)
assert schema not in ("auth","storage","vault","extensions","pg_catalog","information_schema") and "prod" not in schema.lower()
env = dict(os.environ, PGSSLMODE="require", PGOPTIONS="-c default_transaction_read_only=on -c statement_timeout=120000")
import psycopg
with psycopg.connect(os.environ["DATABASE_URL"], options="-c default_transaction_read_only=on -c statement_timeout=20000", connect_timeout=8) as db:
    print("COUNTS", schema, db.execute('''select count(*)||' '||sum((xpath('/row/c/text()', query_to_xml(format('select count(*) c from %I.%I',schemaname,tablename),false,true,'')))[1]::text::bigint) from pg_tables where schemaname='public' ''').fetchone()[0], file=sys.stderr)
# No source credentials are included in shell/SSM command arguments or output.
subprocess.run(["pg_dump","--dbname="+os.environ["DATABASE_URL"],"--schema="+schema,"--format=custom","--no-owner","--no-acl","--lock-wait-timeout=5s"],env=env,check=True,timeout=150)
PY
then echo 'BLOCKED: source dump failed (details withheld)'; exit 1; fi
test -s "$work/app.dump"
if ! docker exec -i "$backend" pg_restore --list < "$work/app.dump" > "$work/list" 2>"$work/restore.err"; then echo 'BLOCKED: archive catalogue could not be read'; exit 1; fi
grep -Eq 'TABLE DATA .*(content_studentrecord|auth_user)' "$work/list" || { echo 'BLOCKED: expected application tables are missing'; exit 1; }
digest=$(sha256sum "$work/app.dump" | cut -d ' ' -f1)
status=$(curl --fail --silent --show-error --max-time 120 -X PUT """ + shlex.join(upload_headers) + """ -H 'If-None-Match: *' --upload-file "$work/app.dump" """ + shlex.quote(url) + """ -o "$work/upload-response" -w '%{http_code}' 2>"$work/upload.err") || { echo 'BLOCKED: private encrypted backup upload failed'; exit 1; }
[[ "$status" == 200 ]] || { echo "BLOCKED: S3 PUT returned HTTP $status"; exit 1; }
grep -E '^COUNTS public [0-9]+ [0-9]+$' "$work/dump.err" || { echo 'BLOCKED: source rows could not be counted'; exit 1; }
printf 'PASS: staging dump uploaded; bytes=%s sha256=%s\n' "$(wc -c < "$work/app.dump")" "$digest"
"""
encoded = base64.b64encode(script.encode()).decode()
response = ssm.send_command(InstanceIds=[host], DocumentName="AWS-RunShellScript", TimeoutSeconds=90,
    Parameters={"commands":["printf '%s' "+shlex.quote(encoded)+" | base64 -d | bash"],"executionTimeout":["300"]},
    Comment="Capture staging application recovery point (no database credential in command)")
command = response["Command"]["CommandId"]
for _ in range(93):
    time.sleep(4)
    try:
        result = ssm.get_command_invocation(CommandId=command, InstanceId=host)
    except ssm.exceptions.InvocationDoesNotExist:
        continue
    if result["Status"] == "Success":
        match = re.search(r"PASS: staging dump uploaded; bytes=\s*([0-9]+) sha256=([a-f0-9]{64})", result.get("StandardOutputContent","").strip())
        if not match or int(match.group(1)) <= 0:
            raise SystemExit("BLOCKED: remote command completed without verified upload marker")
        print("SOURCE", re.search(r"COUNTS public [0-9]+ [0-9]+", result["StandardOutputContent"]).group(0))
        print("PASS: remote S3 PUT returned 200; uploaded bytes:", match.group(1))
        break
    if result["Status"] not in ("Pending","InProgress","Delayed"):
        safe = [line for line in result.get("StandardOutputContent","").splitlines() if re.fullmatch(r"BLOCKED: [A-Za-z0-9 ();:-]+",line)]
        print("\n".join(safe))
        raise SystemExit("BLOCKED: remote backup command "+result["Status"])
else:
    ssm.cancel_command(CommandId=command)
    raise SystemExit("BLOCKED: backup command timeout")
head = s3.head_object(**args, Key=key)
assert head["ServerSideEncryption"] == algorithm and head["ContentLength"] == int(match.group(1)) and head.get("VersionId")
if kms_key and kms_key.startswith("arn:"):
    assert head.get("SSEKMSKeyId") == kms_key
print("AUDIT_VERSIONED_STAGING_BACKUP", key, head["LastModified"].isoformat(), head["ContentLength"], match.group(2))
print("AUDIT_BACKUP_CATALOGUE_OK: full restore not run; no database archive or credentials entered the runner")

with open(os.environ["GITHUB_ENV"], "a") as f:
    f.write(f"BACKUP_KEY={key}\nBACKUP_SHA={match.group(2)}\nBACKUP_SIZE={head['ContentLength']}\nBACKUP_VERSION={head['VersionId']}\n")
