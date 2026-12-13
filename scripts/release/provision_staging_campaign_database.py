"""Create, encrypt, and independently verify the approved staging-only DB role."""
import base64
import json
import os
import re
import time
import traceback
from pathlib import Path

import boto3
import psycopg
from botocore.exceptions import ClientError
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa

ACCOUNT = "110156539003"
REGION = "eu-north-1"
CLUSTER = "amaris-ecs-staging"
SERVICE = "amaris-web-staging-stateless"
PARAM = "/amaris/staging/campaign/database-url"
ARN = f"arn:aws:ssm:{REGION}:{ACCOUNT}:parameter{PARAM}"
DIGEST = "sha256:64295c4c8be7ccb37f334d092cadbf1caf248091ea7e82cfb1b99954c5eadfdf"
ROLE = "amaris_campaign_staging"


def locate(ecs):
    service, = ecs.describe_services(cluster=CLUSTER, services=[SERVICE])["services"]
    assert service["status"] == "ACTIVE" and service["runningCount"] == service["desiredCount"] == 2
    ids = ecs.list_tasks(cluster=CLUSTER, serviceName=SERVICE, desiredStatus="RUNNING")["taskArns"]
    assert len(ids) == 2
    tasks = ecs.describe_tasks(cluster=CLUSTER, tasks=ids)["tasks"]
    assert len(tasks) == 2 and len({task["containerInstanceArn"] for task in tasks}) == 2
    for row in tasks:
        assert row["healthStatus"] == "HEALTHY" and row["taskDefinitionArn"] == service["taskDefinition"]
        backend, = [container for container in row["containers"] if container["name"] == "backend"]
        assert backend["imageDigest"] == DIGEST
    row = sorted(tasks, key=lambda task: task["taskArn"])[0]
    backend, = [container for container in row["containers"] if container["name"] == "backend"]
    runtime = backend["runtimeId"]
    assert re.fullmatch(r"[a-f0-9]{64}", runtime)
    host, = ecs.describe_container_instances(cluster=CLUSTER,
                containerInstances=[row["containerInstanceArn"]])["containerInstances"]
    assert host["agentConnected"] and re.fullmatch(r"i-[a-f0-9]+", host["ec2InstanceId"])
    return host["ec2InstanceId"], runtime


def invoke(ssm, host, runtime, action, public="-"):
    code = Path("scripts/release/campaign_database_inside.py").read_text()
    migration = base64.b64encode(Path("backend/marketing/migrations/0003_stagedcampaign.py").read_bytes()).decode()
    assert action in {"prepare", "enable", "disable"}
    assert re.fullmatch(r"[A-Za-z0-9+/=-]+", public) and re.fullmatch(r"[A-Za-z0-9+/=]+", migration)
    command = f"set -eu\ntimeout --kill-after=2 72 docker exec -i {runtime} python - {action} {public} {migration} <<'CAMPAIGN_APPROVED'\n{code}\nCAMPAIGN_APPROVED"
    token = ssm.send_command(InstanceIds=[host], DocumentName="AWS-RunShellScript", TimeoutSeconds=105,
                            Parameters={"commands":[command], "executionTimeout":["85"]},
                            Comment=f"Approved campaign-only staging DB: {action}")["Command"]["CommandId"]
    for _ in range(45):
        try:
            item = ssm.get_command_invocation(CommandId=token, InstanceId=host)
        except ssm.exceptions.InvocationDoesNotExist:
            time.sleep(2)
            continue
        if item["Status"] in {"Pending", "InProgress", "Delayed"}:
            time.sleep(2)
            continue
        lines = item.get("StandardOutputContent", "").splitlines()
        if item["Status"] != "Success":
            marker = next((l for l in lines if re.fullmatch(r"CAMPAIGN_DB_BLOCKED [A-Za-z0-9_ ]+", l)), "")
            raise RuntimeError(f"STAGING_DATABASE_{action.upper()}_{item['Status']} {marker}")
        return lines
    raise RuntimeError(f"STAGING_DATABASE_{action.upper()}_TIMEOUT")


def verify(dsn):
    cert = Path("backend/marketing/certs/supabase-hosted-root-2021.crt").resolve(strict=True)
    expected = "807025ad50d4ed219d2c9c7d299c004f824eb00cf7f65afef607d07b72e6cafa"
    if x509.load_pem_x509_certificate(cert.read_bytes()).fingerprint(hashes.SHA256()).hex() != expected:
        raise RuntimeError("STAGING_DATABASE_CA_PIN_MISMATCH")
    with psycopg.connect(dsn, connect_timeout=8, sslmode="verify-full", sslrootcert=str(cert)) as db:
        with db.cursor() as cur:
            if not db.pgconn.ssl_in_use:
                raise RuntimeError("STAGING_DATABASE_CLIENT_TLS_NOT_ACTIVE")
            cur.execute("SELECT current_user")
            if cur.fetchone() != (ROLE,):
                raise RuntimeError("STAGING_DATABASE_UNEXPECTED_RUNTIME_ROLE")
            cur.execute("SELECT count(*) FROM public.marketing_campaignbrief WHERE reviewed_at IS NOT NULL")
            cur.fetchone()
            cur.execute("SELECT count(*) FROM public.marketing_stagedcampaign")
            cur.fetchone()
            cur.execute("SELECT relrowsecurity FROM pg_class WHERE oid='public.marketing_stagedcampaign'::regclass")
            if cur.fetchone() != (True,):
                raise RuntimeError("STAGING_DATABASE_CAMPAIGN_LEDGER_RLS_DISABLED")
            cur.execute("SELECT count(*) FROM pg_roles WHERE rolname IN ('anon','authenticated') AND "
                        "has_table_privilege(oid,'public.marketing_stagedcampaign','SELECT,INSERT,UPDATE,DELETE')")
            if cur.fetchone() != (0,):
                raise RuntimeError("STAGING_DATABASE_CAMPAIGN_LEDGER_API_ACCESS")
            cur.execute("SELECT count(*) FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace "
                        "WHERE n.nspname IN ('public','auth','storage') AND c.relkind IN ('r','p','v','m','f') "
                        "AND NOT (n.nspname='public' AND c.relname=ANY(%s)) "
                        "AND has_table_privilege(current_user,c.oid,'SELECT,INSERT,UPDATE,DELETE,TRUNCATE')",
                        [["marketing_campaignbrief","marketing_stagedcampaign","content_announcement","content_announcementmedia"]])
            assert cur.fetchone()[0] == 0
            title = "STAGING ONLY database privilege check"
            cur.execute("INSERT INTO public.content_announcement "
                        "(created_at,updated_at,is_published,publish_at,title,message,link_label,link_url,expires_at,priority) "
                        "VALUES (now(),now(),false,NULL,%s,'Synthetic','', '',NULL,0) RETURNING id", [title])
            notice, = cur.fetchone()
            cur.execute("INSERT INTO public.content_announcementmedia "
                        "(created_at,updated_at,announcement_id,kind,title,file,\"order\") "
                        "VALUES (now(),now(),%s,'video',%s,'marketing/announcements/aws-v1/db-test.mp4',0)", [notice,title])
            assert cur.rowcount == 1
            cur.execute("SAVEPOINT denied_probe")
            try:
                cur.execute("UPDATE public.marketing_campaignbrief SET title=title WHERE false")
            except psycopg.errors.InsufficientPrivilege:
                cur.execute("ROLLBACK TO SAVEPOINT denied_probe")
            else:
                raise AssertionError("Campaign login unexpectedly has campaign-brief edit access.")
            db.rollback()
        with db.cursor() as cur:
            cur.execute("SELECT count(*) FROM public.content_announcement WHERE title=%s", [title])
            assert cur.fetchone()[0] == 0
    print("CAMPAIGN_STAGING_ENCRYPTED_LOGIN_TLS_READ_INSERT_AND_DENIALS_VERIFIED", flush=True)


def main():
    ssm = boto3.client("ssm", region_name=REGION)
    ecs = boto3.client("ecs", region_name=REGION)
    assert boto3.client("sts").get_caller_identity()["Account"] == ACCOUNT
    host, runtime = locate(ecs)
    try:
        previous = ssm.get_parameter(Name=PARAM, WithDecryption=True)["Parameter"]
    except ssm.exceptions.ParameterNotFound:
        previous = None
    if previous:
        assert previous["Type"] == "SecureString" and f"//{ROLE}" in previous["Value"] and "atyhhjwwxgzeurnwayay" in previous["Value"]
        tags = ssm.list_tags_for_resource(ResourceType="Parameter", ResourceId=PARAM).get("TagList",[])
        if any(t["Key"]=="CampaignDatabaseVerified" and t["Value"]=="rls-v1" for t in tags):
            verify(previous["Value"])
        else:
            activate_and_verify(ssm, host, runtime, previous["Value"])
        return
    key = rsa.generate_private_key(public_exponent=65537, key_size=4096)
    public = base64.b64encode(key.public_key().public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo)).decode()
    result = invoke(ssm, host, runtime, "prepare", public)
    wrapped, = [line.split()[1] for line in result if re.fullmatch(r"CAMPAIGN_DB_WRAPPED [A-Za-z0-9+/=]+", line)]
    dsn = key.decrypt(base64.b64decode(wrapped, validate=True),
                      padding.OAEP(mgf=padding.MGF1(hashes.SHA256()), algorithm=hashes.SHA256(), label=None)).decode()
    assert dsn.startswith(f"postgresql://{ROLE}") and "atyhhjwwxgzeurnwayay" in dsn
    assert ssm.put_parameter(Name=PARAM, Value=dsn, Type="SecureString", Overwrite=False,
                             Description="Approved Amaris ECS staging campaign-only PostgreSQL login")["Version"] == 1
    print("CAMPAIGN_STAGING_DATABASE_SECRET_STORED_ENCRYPTED", flush=True)
    activate_and_verify(ssm, host, runtime, dsn)


def activate_and_verify(ssm, host, runtime, dsn):
    try:
        assert "CAMPAIGN_STAGING_LOGIN_ENABLED" in invoke(ssm, host, runtime, "enable")
        verify(dsn)
        ssm.add_tags_to_resource(ResourceType="Parameter", ResourceId=PARAM, Tags=[{"Key":"CampaignDatabaseVerified","Value":"rls-v1"}])
    except BaseException:
        invoke(ssm, host, runtime, "disable")
        raise



if __name__ == "__main__":
    try:
        main()
    except ClientError as err:
        print("STAGING_CAMPAIGN_DB_AWS_BLOCKER", err.operation_name, err.response["Error"]["Code"], flush=True)
        raise SystemExit(1) from None
    except BaseException as err:
        message = str(err) if isinstance(err, RuntimeError) and re.fullmatch(r"STAGING_DATABASE_[A-Za-z0-9_ ]+", str(err)) else ""
        if isinstance(err, psycopg.OperationalError):
            safe = str(err).lower()
            markers = ("timeout", "no route", "password authentication failed", "not permitted to log in", "tenant or user not found", "could not translate host", "ssl", "network is unreachable", "connection refused", "server closed")
            message = " ".join(m for m in markers if m in safe)
        frames = " ".join(f"{frame.name}:{frame.lineno}" for frame in traceback.extract_tb(err.__traceback__) if Path(frame.filename).name == Path(__file__).name)
        print("STAGING_CAMPAIGN_DB_BLOCKER", type(err).__name__, getattr(err, "sqlstate", "") or "", frames, message, flush=True)
        raise SystemExit(1) from None
