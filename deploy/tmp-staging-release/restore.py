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
key = os.environ["BACKUP_KEY"]
checksum = os.environ["BACKUP_SHA"]
assert re.fullmatch(r"[a-f0-9]{64}", checksum)
head = s3.head_object(**args, Key=key)
assert head["ServerSideEncryption"] == algorithm and head["ContentLength"] == int(os.environ["BACKUP_SIZE"])
assert head.get("VersionId") == os.environ["BACKUP_VERSION"]
if kms_key and kms_key.startswith("arn:"):
    assert head.get("SSEKMSKeyId") == kms_key
url = s3.generate_presigned_url("get_object",Params={**args,"Key":key,"VersionId":head["VersionId"]},ExpiresIn=600)
image = os.environ["AUDIT_POSTGRES_IMAGE"]
assert re.fullmatch(r"docker.io/library/postgres@sha256:[a-f0-9]{64}",image)
ids = ecs.list_tasks(cluster=CLUSTER,serviceName=SERVICE,desiredStatus="RUNNING")["taskArns"]
assert len(ids) == 2
active = ecs.describe_tasks(cluster=CLUSTER,tasks=ids)["tasks"]
assert len(active) == 2 and all(t["taskDefinitionArn"] == state["taskDefinition"] and t["healthStatus"]=="HEALTHY" and any(c["name"]=="backend" and c["imageDigest"]==BACKEND for c in t["containers"]) for t in active)
task = sorted(active,key=lambda row:row["taskArn"])[-1]
host, = ecs.describe_container_instances(cluster=CLUSTER,containerInstances=[task["containerInstanceArn"]])["containerInstances"]
instance = host["ec2InstanceId"]
assert re.fullmatch(r"i-[a-f0-9]+",instance)
live_id, = [c["runtimeId"] for c in task["containers"] if c["name"] == "backend"]
assert re.fullmatch(r"[a-f0-9]{64}", live_id)
remote = """set -euo pipefail
umask 077
command -v docker >/dev/null
[[ "$(awk '/MemAvailable:/ {print $2}' /proc/meminfo)" -ge 2359296 ]] || { echo 'BLOCKED: restore host memory headroom is inadequate'; exit 1; }
[[ "$(df -Pk /tmp | awk 'NR==2 {print $4}')" -ge 2097152 ]] || { echo 'BLOCKED: restore host disk headroom is inadequate'; exit 1; }
work=$(mktemp -d)
name=amaris-audit-db-check-20261223
made=0
cleanup() { if [[ "$made" == 1 ]]; then docker rm -f "$name" >/dev/null 2>&1 || true; fi; rm -rf "$work"; }
trap cleanup EXIT
! docker container inspect "$name" >/dev/null 2>&1
if ! curl --fail --silent --max-time 45 -H 'x-amz-expected-bucket-owner: """ + ACCOUNT + """' """ + shlex.quote(url) + """ --output "$work/app.dump"; then echo 'BLOCKED: encrypted S3 recovery point could not be read'; exit 1; fi
printf '%s  %s\\n' """ + checksum + """ "$work/app.dump" | sha256sum --check --status
if ! timeout 100 docker pull --platform linux/arm64 """ + image + """ >/dev/null 2>"$work/docker.err"; then echo 'BLOCKED: pinned isolated PostgreSQL image unavailable'; exit 1; fi
if ! docker run -d --name "$name" --network none --memory=768m --cpus=.5 --pids-limit=96 --tmpfs /var/lib/postgresql/data:rw,nosuid,noexec,size=512m -e POSTGRES_HOST_AUTH_METHOD=trust -e POSTGRES_DB=recovery_check """ + image + """ >/dev/null 2>"$work/run.err"; then echo 'BLOCKED: isolated recovery database could not start'; exit 1; fi
made=1
for try in {1..35}; do
    docker exec --user postgres "$name" pg_isready -q -d recovery_check -U postgres && break
    sleep 1
done
docker exec --user postgres "$name" pg_isready -q -d recovery_check -U postgres
docker exec --user postgres "$name" psql -X -v ON_ERROR_STOP=1 -d recovery_check -c 'CREATE ROLE anon NOLOGIN; CREATE ROLE authenticated NOLOGIN; CREATE ROLE service_role NOLOGIN;' >/dev/null
if ! docker exec -i --user postgres "$name" pg_restore --list < "$work/app.dump" > "$work/toc" 2>"$work/toc.err"; then
    echo 'BLOCKED: isolated PostgreSQL does not read this archive version'; exit 1
fi
# Inspect only the extension namespace on the exact source. It supplies the
# platform dependency for the separate temporary DB; source access is read-only.
if ! docker exec -i """ + live_id + """ python - > "$work/trgm.schema" 2>"$work/metadata.err" <<'VERIFY_TRGM_SOURCE'
import os
from urllib.parse import urlsplit
import psycopg
for line in os.environ.get("AMARIS_RUNTIME_ENV", "").splitlines():
    key, eq, value = line.partition("=")
    if eq:
        os.environ.setdefault(key, value)
url = os.environ["DATABASE_URL"]
p = urlsplit(url)
ref = "atyhhjwwxgzeurnwayay"
assert p.path == "/postgres"
assert p.hostname == f"db.{ref}.supabase.co" or (p.hostname.endswith(".pooler.supabase.com") and (p.username or "").endswith("." + ref))
with psycopg.connect(url, options="-c default_transaction_read_only=on -c statement_timeout=5000", connect_timeout=6) as db:
    with db.cursor() as cur:
        cur.execute("select n.nspname from pg_extension e join pg_namespace n on n.oid=e.extnamespace where e.extname='pg_trgm'")
        row = cur.fetchone()
        assert row and row[0] in ("public","extensions")
        print(row[0])
VERIFY_TRGM_SOURCE
then echo 'BLOCKED: source extension namespace could not be verified'; exit 1; fi
schema="$(cat "$work/trgm.schema")"
[[ "$schema" == public || "$schema" == extensions ]]
docker exec --user postgres "$name" psql -X -v ON_ERROR_STOP=1 -d recovery_check -c "CREATE SCHEMA IF NOT EXISTS $schema; CREATE EXTENSION IF NOT EXISTS pg_trgm WITH SCHEMA $schema;" >/dev/null
echo "AUDIT_RESTORE_EXTENSION pg_trgm $schema"
# Existing empty public/extensions schemas were initialized above. Preserve
# every dump data entry and only omit duplicate CREATE SCHEMA definitions.
awk -v schema="$schema" '!(/ SCHEMA - public( |$)/ || (schema=="extensions" && / SCHEMA - extensions( |$)/))' "$work/toc" > "$work/toc.filtered"
docker cp "$work/toc.filtered" "$name":/tmp/audit-toc
docker exec "$name" chmod 0644 /tmp/audit-toc
restored=0
for missing in {1..8}; do
    if timeout 55 docker exec -i --user postgres "$name" pg_restore --use-list=/tmp/audit-toc --exit-on-error --single-transaction --no-owner --no-privileges -d recovery_check < "$work/app.dump" >"$work/restore.out" 2>"$work/restore.err"; then
        restored=1
        break
    fi
    role="$(python3 - "$work/restore.err" <<'ISOLATED_ROLE_IDENTIFIER'
import re,sys
from pathlib import Path
msg = Path(sys.argv[1]).read_text(errors="replace")
m = re.search(r'ERROR:\\s+role "([A-Za-z_][A-Za-z_0-9]{0,62})" does not exist', msg)
if m:
    print(m.group(1))
ISOLATED_ROLE_IDENTIFIER
)"
    [[ "$role" =~ ^[A-Za-z_][A-Za-z_0-9]{0,62}$ ]] || break
    docker exec --user postgres "$name" psql -X -v ON_ERROR_STOP=1 -d recovery_check -c "CREATE ROLE \\"$role\\" NOLOGIN NOSUPERUSER NOCREATEROLE NOCREATEDB;" >/dev/null 2>"$work/role.err"
done
if [[ "$restored" != 1 ]]; then
    python3 - "$work/restore.err" <<'SAFE_RESTORE_DIAGNOSTIC'
import sys
from pathlib import Path
raw = Path(sys.argv[1]).read_text(errors="replace").lower()
checks = (
    ("MISSING_VECTOR", ("vector", "does not exist")),
    ("MISSING_AUTH_USERS", ("auth.users", "does not exist")),
    ("MISSING_AUTH_FUNCTION", ("auth.", "function", "does not exist")),
    ("MISSING_PG_TRGM", ("trgm", "does not exist")),
    ("MISSING_UUID_EXTENSION", ("uuid-", "is not available")),
    ("MISSING_EXTENSION", ("extension", "is not available")),
    ("MISSING_TYPE", ("type", "does not exist")),
    ("MISSING_RELATION", ("relation", "does not exist")),
    ("MISSING_SCHEMA", ("schema", "does not exist")),
    ("MISSING_FUNCTION", ("function", "does not exist")),
    ("MISSING_ROLE", ("role", "does not exist")),
    ("DUPLICATE_OBJECT", ("already exists",)),
    ("ARCHIVE_VERSION", ("unsupported version",)),
    ("UNKNOWN_DATABASE_PARAMETER", ("configuration parameter", "unrecognized")),
    ("CONSTRAINT", ("violates", "constraint")),
    ("TIMEOUT", ("timeout",)),
    ("RESOURCE", ("no space left",)),
    ("CONNECTION", ("connection", "failed")),
    ("TRANSACTION", ("in a transaction block",)),
    ("MUST_BE", ("must be",)),
    ("PERMISSION", ("permission denied",)),
    ("SYNTAX", ("syntax error",)),
    ("ENCODING", ("invalid byte sequence",)),
)
result = next((label for label, words in checks if all(w in raw for w in words)), "NO_CLASSIFIED_DATABASE_ERROR")
print("BLOCKED: restore diagnostic " + result)
SAFE_RESTORE_DIAGNOSTIC
    exit 1
fi
test "$(docker exec --user postgres "$name" psql -XAt -v ON_ERROR_STOP=1 -d recovery_check -c "select count(*) >= 2 from pg_catalog.pg_class where relname in ('django_migrations','content_studentrecord') and relkind='r'")" = t
printf 'AUDIT_RESTORE_COUNTS public %s\\n' "$(docker exec -i --user postgres "$name" psql -XAt -v ON_ERROR_STOP=1 -d recovery_check <<'SQL'
select count(*)||' '||sum((xpath('/row/c/text()', query_to_xml(format('select count(*) c from %I.%I',schemaname,tablename),false,true,'')))[1]::text::bigint) from pg_tables where schemaname='public'
SQL
)"
echo 'AUDIT_RESTORE_VERIFIED pinned encrypted S3 version hash matches and application tables loaded'
"""
packed = base64.b64encode(remote.encode()).decode()
resp = ssm.send_command(InstanceIds=[instance],DocumentName="AWS-RunShellScript",TimeoutSeconds=75,
    Parameters={"commands":["printf '%s' "+shlex.quote(packed)+" | base64 -d | bash"], "executionTimeout":["320"]},
    Comment="Verify one Stockholm recovery point in a disposable loopback-isolated database")
command = resp["Command"]["CommandId"]
for _ in range(91):
    time.sleep(4)
    try:
        result = ssm.get_command_invocation(CommandId=command,InstanceId=instance)
    except ssm.exceptions.InvocationDoesNotExist:
        continue
    safe = [line for line in result.get("StandardOutputContent","").splitlines() if line.startswith(("AUDIT_RESTORE_VERIFIED","AUDIT_RESTORE_EXTENSION","AUDIT_RESTORE_COUNTS","BLOCKED:")) and re.fullmatch(r"[a-zA-Z0-9_ :;.-]+",line)]
    if result["Status"] == "Success":
        assert any(line.startswith("AUDIT_RESTORE_VERIFIED") for line in safe)
        print(*safe,sep="\\n")
        break
    if result["Status"] not in ("Pending","InProgress","Delayed"):
        print(*safe,sep="\\n")
        raise SystemExit("BLOCKED: isolated restore task "+result["Status"])
else:
    ssm.cancel_command(CommandId=command,InstanceIds=[instance])
    raise SystemExit("BLOCKED: isolated restore timed out")
