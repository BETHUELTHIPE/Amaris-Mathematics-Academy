"""Back up the website database to private S3, then prove the S3 copy restores.

python scripts/backup/database_to_s3.py setup              create or check the buckets and their clean-up rules
python scripts/backup/database_to_s3.py SITE  back up one database, then restore the S3 copy and compare every table

SITE is staging (Supabase), staging-rds (AWS, needs scripts/backup/rds_tunnel.sh first) or production (Supabase).

The Actions log is public, so nothing here prints hosts, credentials, rows or raw database errors.
"""

import argparse
import datetime
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from urllib.parse import unquote, urlsplit

import boto3
from botocore.exceptions import ClientError

REGION = "eu-north-1"
IMAGE = "postgres:17-alpine"
RESTORE = "amaris-backup-restore-check"
PROJECTS = {"staging": "atyhhjwwxgzeurnwayay", "production": "epkcuseloinygkakxxdu"}
# Schemas each backup must hold. Sign-in accounts and the assistant's history stay in Supabase after the move to RDS.
REQUIRED = {
    "staging": ["public", "auth", "amaris_assistant"],
    "staging-rds": ["public", "amaris_reporting"],
    "production": ["public", "auth"],
}
# Added when they exist and the login may read them.
OPTIONAL = {"production": ["amaris_assistant"]}
STAGING_PARAMETER = "/amaris/aws-staging/backend"
RDS_PARAMETER = "/amaris/staging/app-postgres/rds/runtime"
RDS_TUNNEL = "127.0.0.1:6543"
RDS_DATABASE = "amaris_web_staging"
PRODUCTION_CONNECTION = Path(__file__).resolve().parents[1] / "release/production_backup_connection.py"
READ_ONLY = "-c default_transaction_read_only=on -c statement_timeout=300000"
RULES = [
    {
        "ID": f"amaris-{name}-backups",
        "Status": "Enabled",
        "Filter": {"Prefix": f"{name}/"},
        "Expiration": {"Days": days},
        "NoncurrentVersionExpiration": {"NoncurrentDays": 7},
        "AbortIncompleteMultipartUpload": {"DaysAfterInitiation": 7},
    }
    for name, days in (("daily", 35), ("monthly", 400))
]
COUNTS = """select coalesce(json_object_agg(schemaname||'.'||tablename,
  (xpath('/row/c/text()', query_to_xml(format('select count(*) c from %I.%I',schemaname,tablename),
  false,true,'')))[1]::text::bigint),'{}')
  from pg_tables where schemaname in (SCHEMAS)"""
SAFE_ERROR = re.compile(
    r'permission denied for \w+ \w+|(?:role|schema|relation|function|type|extension|table) "?[\w.]+"?(?:\([\w, ]*\))? '
    r"(?:does not exist|already exists|is not available)|server version mismatch|statement timeout|"
    r"violates [\w ]+ constraint|row-level security"
)


class Blocked(Exception):
    """A check failed. The message is safe to print."""


def bucket_name(environment, account):
    return f"amaris-{environment}-db-recovery-{account}-{REGION}"


def object_keys(now, site, run):
    """Return the daily key, plus a monthly key on the first day of the month."""
    name = f"{now:%Y-%m-%d}-{site}-{run}.dump"
    return [f"daily/{name}"] + ([f"monthly/{name}"] if now.day == 1 else [])


def check_connection(value, project):
    url = urlsplit(value)
    user, host = unquote(url.username or ""), url.hostname or ""
    pooler = host.endswith(".pooler.supabase.com") and user.endswith(f".{project}")
    if (
        url.scheme not in ("postgres", "postgresql")
        or url.path != "/postgres"
        or not url.password
        or not (pooler or host == f"db.{project}.supabase.co")
        or re.search(r"[\x00-\x20]", value)
    ):
        raise Blocked("the database connection is not the expected Supabase project")
    return value


def tunnel_connection(value):
    """Send the saved RDS login through the private tunnel to the website's database."""
    url = urlsplit(value.strip())
    login, at, host = url.netloc.rpartition("@")
    expected = (url.hostname or "").endswith(f".{REGION}.rds.amazonaws.com")
    if (
        url.scheme not in ("postgres", "postgresql")
        or not (at and url.password and expected)
        or re.search(r"\s", login)
    ):
        raise Blocked("the saved connection is not the expected RDS database")
    return f"postgresql://{login}@{RDS_TUNNEL}/{RDS_DATABASE}"


def compare(before, restored, after):
    """Every table must be restored with a row count the live table had during the backup."""
    if not restored or set(before) != set(restored):
        raise Blocked(f"table lists differ: {len(before)} in the database, {len(restored)} restored")
    # A table dropped while the backup ran has no "after" count, so only its first count is used.
    ranges = {t: sorted((n, after.get(t, n))) for t, n in before.items()}
    wrong = [t for t, n in restored.items() if not ranges[t][0] <= n <= ranges[t][1]]
    if wrong:
        raise Blocked(f"row counts differ in {len(wrong)} table(s): {', '.join(sorted(wrong)[:10])}")
    return len(restored), sum(restored.values())


def run(command, what, **kwargs):
    done = subprocess.run(command, stdout=kwargs.pop("stdout", subprocess.PIPE), stderr=subprocess.PIPE, **kwargs)
    if done.returncode:
        reasons = sorted(set(SAFE_ERROR.findall(done.stderr.decode(errors="replace"))))
        raise Blocked(f"{what} failed: {'; '.join(reasons[:8]) or 'details withheld'}")
    return done.stdout


def source(work, *command):
    docker = ["docker", "run", "--rm", "-i", "--network", "host", "--env-file", str(work / "db.env")]
    settings = ["-e", "PGSSLMODE=require", "-e", f"PGOPTIONS={READ_ONLY}"]
    return [*docker, *settings, IMAGE, "sh", "-ec", 'exec "$@" --dbname="$SOURCE_DATABASE_URL"', "sh", *command]


def query_source(work, sql):
    return (
        run(source(work, "psql", "-XAtq", "-v", "ON_ERROR_STOP=1", "-c", sql), "reading the database").decode().strip()
    )


def query_restored(sql):
    command = ["docker", "exec", RESTORE, "psql", "-U", "postgres", "-XAtq", "-v", "ON_ERROR_STOP=1", "-c", sql]
    return run(command, "checking the restored copy").decode().strip()


def counts_sql(schemas):
    return COUNTS.replace("SCHEMAS", ",".join(f"'{s}'" for s in schemas))


def write_connection(site, work):
    if site == "production":
        run([sys.executable, str(PRODUCTION_CONNECTION), str(work)], "preparing the production connection")
        return
    name = RDS_PARAMETER if site == "staging-rds" else STAGING_PARAMETER
    reply = boto3.client("ssm", region_name=REGION).get_parameter(Name=name, WithDecryption=True)
    value = reply["Parameter"]["Value"]
    lines = [x.partition("=")[2].strip().strip("\"'") for x in value.splitlines() if x.startswith("DATABASE_URL=")]
    if site == "staging-rds":
        url = tunnel_connection(lines[0] if lines else value)
    else:
        url = check_connection(lines[0] if lines else "", PROJECTS[site])
    (work / "db.env").write_text(f"SOURCE_DATABASE_URL={url}\n")


def choose_schemas(site, readable):
    missing = [name for name in REQUIRED[site] if name not in readable]
    if missing:
        raise Blocked(f"this login may not read all of: {', '.join(missing)}")
    return REQUIRED[site] + [name for name in OPTIONAL.get(site, []) if name in readable]


def readable_schemas(work):
    """Name the schemas in which this login may read every table and counter."""
    sql = """select n.nspname from pg_namespace n
      where n.nspname in ('public','auth','amaris_assistant','amaris_reporting') and has_schema_privilege(n.oid,'usage')
      and not exists (select 1 from pg_class c where c.relnamespace=n.oid and c.relkind in ('r','p','S')
        and not has_table_privilege(c.oid,'select'))"""
    return query_source(work, sql).splitlines()


def restore(work, dump, schemas):
    subprocess.run(["docker", "rm", "-f", RESTORE], capture_output=True)
    start = ["docker", "run", "-d", "--name", RESTORE, "--network", "none"]
    run([*start, "-e", "POSTGRES_HOST_AUTH_METHOD=trust", IMAGE], "starting the restore check")
    for _ in range(40):
        # The image restarts PostgreSQL once while it sets up; TCP only answers after that.
        if not subprocess.run(["docker", "exec", RESTORE, "pg_isready", "-q", "-h", "127.0.0.1"]).returncode:
            break
        time.sleep(1)
    else:
        raise Blocked("the restore check database did not start")
    # Supabase supplies roles and extensions outside the backup, so recreate them by name.
    roles = query_source(work, "select rolname from pg_roles where rolname !~ '^pg_' and rolname <> 'postgres'")
    for role in roles.splitlines():
        query_restored('create role "{}" nologin'.format(role.replace('"', '""')))
    extensions = query_source(
        work,
        """select e.extname||' '||n.nspname from pg_extension e join pg_namespace n on n.oid=e.extnamespace
           where e.extname in ('pg_trgm','pgcrypto','uuid-ossp','citext','unaccent','btree_gin','btree_gist')""",
    )
    for name, schema in (line.split() for line in extensions.splitlines()):
        query_restored(f'create schema if not exists "{schema}"')
        query_restored(f'create extension if not exists "{name}" with schema "{schema}"')
    if "auth" not in schemas:
        # Only for the check: public tables and rules point at Supabase's sign-in schema.
        query_restored("create schema auth; create table auth.users(id uuid primary key)")
        query_restored("create function auth.uid() returns uuid language sql stable return null::uuid")
        query_restored("create function auth.jwt() returns jsonb language sql stable return null::jsonb")
        query_restored("create function auth.role() returns text language sql stable return null::text")
    run(["docker", "cp", str(dump), f"{RESTORE}:/tmp/app.dump"], "copying the backup into the restore check")
    listing = run(["docker", "exec", RESTORE, "pg_restore", "--list", "/tmp/app.dump"], "reading the backup").decode()
    wanted = [line for line in listing.splitlines() if not re.search(r" SCHEMA - public( |$)", line)]
    (work / "contents").write_text("\n".join(wanted) + "\n")
    run(["docker", "cp", str(work / "contents"), f"{RESTORE}:/tmp/contents"], "copying the backup list")
    command = ["docker", "exec", RESTORE, "pg_restore", "-U", "postgres", "-d", "postgres", "--use-list=/tmp/contents",
               "--exit-on-error", "--no-owner", "--no-privileges"]  # fmt: skip
    run([*command, "--section=pre-data", "--section=data", "/tmp/app.dump"], "restoring the backup")
    if "auth" not in schemas:
        # Give the links to sign-in accounts something to point at, using ids already in the restored rows.
        links = query_restored(
            "select 1 from pg_class c join pg_namespace n on n.oid=c.relnamespace"
            " where n.nspname='public' and c.relname='student_profiles'"
        )
        if links:
            query_restored("insert into auth.users(id) select id from public.student_profiles on conflict do nothing")
    run([*command, "--section=post-data", "/tmp/app.dump"], "restoring the backup's links and rules")


def check_bucket(s3, bucket, owner):
    if not all(s3.get_public_access_block(Bucket=bucket, **owner)["PublicAccessBlockConfiguration"].values()):
        raise Blocked("the backup bucket is not fully private")
    if s3.get_bucket_versioning(Bucket=bucket, **owner).get("Status") != "Enabled":
        raise Blocked("the backup bucket does not keep versions")


def backup(site):
    s3 = boto3.client("s3", region_name=REGION)
    account = boto3.client("sts", region_name=REGION).get_caller_identity()["Account"]
    bucket, owner = bucket_name(site.removesuffix("-rds"), account), {"ExpectedBucketOwner": account}
    check_bucket(s3, bucket, owner)
    keys = object_keys(datetime.datetime.now(datetime.UTC), site, os.getenv("GITHUB_RUN_ID", "manual"))
    os.umask(0o077)
    with tempfile.TemporaryDirectory() as directory:
        work = Path(directory)
        try:
            write_connection(site, work)
            schemas = choose_schemas(site, readable_schemas(work))
            before = json.loads(query_source(work, counts_sql(schemas)))
            dump = work / "app.dump"
            command = ["pg_dump", "--format=custom", "--no-owner", "--no-privileges", "--lock-wait-timeout=10s"]
            with dump.open("wb") as target:
                run(source(work, *command, *(f"--schema={s}" for s in schemas)), "the database backup", stdout=target)
            after = json.loads(query_source(work, counts_sql(schemas)))
            digest = hashlib.sha256(dump.read_bytes()).hexdigest()
            for key in keys:
                with dump.open("rb") as body:
                    s3.put_object(Bucket=bucket, Key=key, Body=body, Metadata={"sha256": digest}, **owner)
            copy = work / "from-s3.dump"
            copy.write_bytes(s3.get_object(Bucket=bucket, Key=keys[0], **owner)["Body"].read())
            if hashlib.sha256(copy.read_bytes()).hexdigest() != digest:
                raise Blocked("the copy in S3 does not match the backup")
            restore(work, copy, schemas)
            tables, rows = compare(before, json.loads(query_restored(counts_sql(schemas))), after)
            for key in keys:
                tags = {"TagSet": [{"Key": "restore-tested", "Value": "yes"}]}
                s3.put_object_tagging(Bucket=bucket, Key=key, Tagging=tags, **owner)
        finally:
            subprocess.run(["docker", "rm", "-f", RESTORE], capture_output=True)
    size = round(s3.head_object(Bucket=bucket, Key=keys[0], **owner)["ContentLength"] / 1e6, 2)
    print(f"PASS: {site} saved to S3 and restored from it: {tables} tables, {rows} rows, {size} MB")
    print("Included:", ", ".join(schemas))
    left_out = [name for name in OPTIONAL.get(site, []) if name not in schemas]
    if left_out:
        print("NOT included, missing or not readable by this login:", ", ".join(left_out))
    print("Saved as:", ", ".join(keys))


def lifecycle_rules(existing):
    """Add our rules and keep any others, because S3 replaces the whole list."""
    ours = {rule["ID"] for rule in RULES}
    return [rule for rule in existing if rule.get("ID") not in ours] + RULES


def saved_today(s3, bucket, owner, site, now):
    """Say whether a restore-tested backup of this site was already saved today (UTC)."""
    prefix = f"daily/{now:%Y-%m-%d}-{site}-"
    for item in s3.list_objects_v2(Bucket=bucket, Prefix=prefix, **owner).get("Contents", []):
        name = item["Key"].removeprefix(prefix).removesuffix(".dump")
        # "staging" is also the start of "staging-rds", so what follows must be only the run number.
        if name.isdecimal():
            tags = s3.get_object_tagging(Bucket=bucket, Key=item["Key"], **owner)["TagSet"]
            if {"Key": "restore-tested", "Value": "yes"} in tags:
                return True
    return False


def report_due(site):
    """Tell the workflow whether this automatic run is still needed."""
    account = boto3.client("sts", region_name=REGION).get_caller_identity()["Account"]
    bucket = bucket_name(site.removesuffix("-rds"), account)
    now = datetime.datetime.now(datetime.UTC)
    done = saved_today(boto3.client("s3", region_name=REGION), bucket, {"ExpectedBucketOwner": account}, site, now)
    print(f"{site}: {'already backed up today' if done else 'backup needed'}")
    with open(os.environ["GITHUB_OUTPUT"], "a") as output:
        output.write(f"needed={'false' if done else 'true'}\n")


def setup():
    s3 = boto3.client("s3", region_name=REGION)
    account = boto3.client("sts", region_name=REGION).get_caller_identity()["Account"]
    owner = {"ExpectedBucketOwner": account}
    for environment in PROJECTS:
        bucket = bucket_name(environment, account)
        try:
            s3.head_bucket(Bucket=bucket, **owner)
        except ClientError as error:
            if error.response["Error"]["Code"] not in ("404", "NoSuchBucket"):
                raise
            s3.create_bucket(Bucket=bucket, CreateBucketConfiguration={"LocationConstraint": REGION})
            private = ("BlockPublicAcls", "IgnorePublicAcls", "BlockPublicPolicy", "RestrictPublicBuckets")
            s3.put_public_access_block(Bucket=bucket, PublicAccessBlockConfiguration=dict.fromkeys(private, True))
            s3.put_bucket_versioning(Bucket=bucket, VersioningConfiguration={"Status": "Enabled"})
            print(f"Created the private {environment} backup bucket")
        check_bucket(s3, bucket, owner)
        try:
            existing = s3.get_bucket_lifecycle_configuration(Bucket=bucket, **owner)["Rules"]
        except ClientError as error:
            if error.response["Error"]["Code"] != "NoSuchLifecycleConfiguration":
                raise
            existing = []
        s3.put_bucket_lifecycle_configuration(
            Bucket=bucket, LifecycleConfiguration={"Rules": lifecycle_rules(existing)}, **owner
        )
        print(f"PASS: {environment} bucket is private, keeps versions and removes old backups")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("action", choices=["setup", *REQUIRED])
    parser.add_argument("--check-due", action="store_true", help="only report whether SITE still needs a backup today")
    arguments = parser.parse_args()
    action = arguments.action
    try:
        if action == "setup":
            setup()
        elif arguments.check_due:
            report_due(action)
        else:
            backup(action)
    except Blocked as error:
        raise SystemExit(f"BLOCKED: {error}") from None
    except ClientError as error:
        raise SystemExit(f"BLOCKED: AWS refused {error.operation_name}: {error.response['Error']['Code']}") from None
