"""TEMPORARY: load the restore-tested S3 backup of the live database into the new live RDS server and compare every table.

The live Supabase database is not touched. Prints no hosts, credentials, rows or per-table counts.
"""
import json, os, re, secrets, subprocess, sys, tempfile, time
from pathlib import Path
from urllib.parse import quote
import boto3
R, NAME, ROLE, PARAM, IMG = "eu-north-1", "amaris_production", "amaris_app_production", "/amaris/production/app-postgres/rds/runtime", "postgres:17-alpine"
say = lambda *a: print("MOVE", *a, flush=True)
aws = lambda n: boto3.client(n, region_name=R)
d = aws("rds").describe_db_instances(DBInstanceIdentifier="amaris-production-postgres")["DBInstances"][0]
assert not d["PubliclyAccessible"] and d["StorageEncrypted"] and d["DeletionProtection"] and d["BackupRetentionPeriod"] == 7
m = json.loads(aws("secretsmanager").get_secret_value(SecretId=d["MasterUserSecret"]["SecretArn"])["SecretString"]); H = d["Endpoint"]["Address"]
subprocess.run(["sudo", "tee", "-a", "/etc/hosts"], input=f"127.0.0.1 {H}\n".encode(), stdout=subprocess.DEVNULL, check=True)
PW = secrets.token_urlsafe(36); print("::add-mask::" + PW)
ADMIN = f"postgresql://{quote(m['username'])}:{quote(m['password'], safe='')}@{H}:6543"
DST = f"postgresql://{ROLE}:{PW}@{H}:6543"
work = Path(tempfile.mkdtemp()); os.chmod(work, 0o755)
acct = aws("sts").get_caller_identity()["Account"]; B = dict(Bucket=f"amaris-production-db-recovery-{acct}-{R}", ExpectedBucketOwner=acct); s3 = aws("s3")
key = max(o["Key"] for o in s3.list_objects_v2(Prefix="daily/", **B)["Contents"])
assert {"Key": "restore-tested", "Value": "yes"} in s3.get_object_tagging(Key=key, **B)["TagSet"]
(work / "a.dump").write_bytes(s3.get_object(Key=key, **B)["Body"].read()); say("using backup", key)
def pg(url, *cmd, ok=True, local=False):
    e = {**os.environ, "U": url, "PGSSLMODE": "disable" if local else "require"}
    r = subprocess.run(["docker", "run", "--rm", "--network", "host", "-e", "U", "-e", "PGSSLMODE", "-v", f"{work}:/w:ro", IMG, "sh", "-c", 'exec "$@" --dbname="$U"', "sh", *cmd], env=e, capture_output=True, text=True)
    if r.returncode and ok:
        for l in [l for l in r.stderr.splitlines() if "rror" in l][:10]: say("  problem:", re.sub(r"\([^)]*\)=\([^)]*\)", "(hidden)", l).replace(H, "HOST")[:220])
        raise SystemExit("MOVE failed at " + cmd[0])
    return r.stdout
sql = lambda url, q, **k: pg(url, "psql", "-XAtq", "-v", "ON_ERROR_STOP=1", "-c", q, **k).strip()
COUNT = "select json_object_agg(tablename,(xpath('/row/c/text()',query_to_xml(format('select count(*)||md5(coalesce(string_agg(t::text,''|'' order by t::text collate \"C\"),'''')) c from public.%I t',tablename),false,true,'')))[1]::text) from pg_tables where schemaname='public'"
SHAPE = "select json_object_agg(k,n) from (select 'indexes' k,count(*) n from pg_indexes where schemaname='public' union all select 'constraints '||contype::text,count(*) from pg_constraint where connamespace='public'::regnamespace and contype in ('p','f','u','c') group by contype union all select 'columns',count(*) from information_schema.columns where table_schema='public') x"
SEQ = "select json_object_agg(sequencename, coalesce(last_value,0)) from pg_sequences where schemaname='public'"
subprocess.run(["docker", "run", "-d", "--name", "ref", "-p", "127.0.0.1:7000:5432", "-e", "POSTGRES_HOST_AUTH_METHOD=trust", IMG], check=True, capture_output=True)
REF = "postgresql://postgres@127.0.0.1:7000/postgres"
for _ in range(30):
    if pg(REF, "psql", "-XAtqc", "select 1", ok=False, local=True).strip() == "1": break
    time.sleep(1)
toc = subprocess.run(["docker", "run", "--rm", "-v", f"{work}:/w", IMG, "pg_restore", "-l", "/w/a.dump"], capture_output=True, text=True, check=True).stdout.splitlines()
text = subprocess.run(["docker", "run", "--rm", "-v", f"{work}:/w", IMG, "pg_restore", "-s", "-f", "-", "/w/a.dump"], capture_output=True, text=True, check=True).stdout
auth_fk = re.findall(r"ADD CONSTRAINT (\w+) FOREIGN KEY[^;]*REFERENCES auth\.", text)
skip = [l for l in toc if re.search(r" (POLICY|EXTENSION) | SCHEMA - public |COMMENT - (SCHEMA public|EXTENSION)", l) or any(" FK CONSTRAINT " in l and f" {c} " in l for c in auth_fk)]
(work / "toc").write_text("\n".join(l for l in toc if l not in skip))
say("left out, because they only work inside Supabase:", len(skip), "entries, links to sign-in accounts:", len(auth_fk))
trgm = "gin_trgm_ops" in text
def load(url, admin, local=False):
    if trgm: sql(admin, "create extension if not exists pg_trgm schema public", local=local)
    pg(url, "pg_restore", "-j", "4", "--no-owner", "--no-acl", "--exit-on-error", "-L", "/w/toc", "/w/a.dump", local=local)
load(REF, REF, local=True)
want = [json.loads(sql(REF, q, local=True)) for q in (COUNT, SHAPE, SEQ)]
assert not aws("ssm").describe_parameters(ParameterFilters=[{"Key": "Name", "Values": [PARAM]}])["Parameters"], "already loaded"
# Clear only this script's own unfinished first load; its login was never saved, so nothing can be using it.
if sql(ADMIN + "/postgres", f"select count(*) from pg_roles where rolname='{ROLE}'") == "1":
    sql(ADMIN + "/postgres", f"grant {ROLE} to {m['username']}"); sql(ADMIN + "/postgres", f"drop database if exists {NAME} with (force)"); sql(ADMIN + "/postgres", f"drop role {ROLE}"); say("cleared the unfinished first load")
sql(ADMIN + "/postgres", f"create role {ROLE} login password '{PW}'"); sql(ADMIN + "/postgres", f"grant {ROLE} to {m['username']}")
def make(n):
    sql(ADMIN + "/postgres", f"create database {n} owner {ROLE}"); sql(ADMIN + "/postgres", f"revoke connect, temporary on database {n} from public"); sql(f"{ADMIN}/{n}", f"alter schema public owner to {ROLE}")
make(NAME); load(f"{DST}/{NAME}", f"{ADMIN}/{NAME}"); sql(f"{DST}/{NAME}", "analyze")
got = [json.loads(sql(f"{DST}/{NAME}", q)) for q in (COUNT, SHAPE, SEQ)]
bad = [k for k in want[0] if want[0][k] != got[0].get(k)]
say("tables", len(got[0]), "rows", sum(int(v[:-32]) for v in got[0].values()), "different contents", bad, "structure same", want[1] == got[1], "number counters same", want[2] == got[2])
assert not bad and want == got
aws("ssm").put_parameter(Name=PARAM, Type="SecureString", Value=f"postgresql://{ROLE}:{PW}@{H}:5432/{NAME}", Description="Live website database on RDS. Not used by any site until launch.", Tags=[{"Key": "Project", "Value": "Amaris"}, {"Key": "Environment", "Value": "production"}])
say("live data is on RDS and its login is saved")
# Would the new website's code be able to upgrade this data at launch? Try it on a second, short-lived copy.
try:
    make("amaris_upgrade_check"); load(f"{DST}/amaris_upgrade_check", f"{ADMIN}/amaris_upgrade_check")
    env = {**os.environ, "DATABASE_URL": f"{DST}/amaris_upgrade_check", "DATABASE_SSL_REQUIRED": "true", "DATABASE_SCHEMA": "public", "SUPABASE_DATABASE_REQUIRED": "true", "AWS_RDS_DATABASE_HOST": H, "DJANGO_DEBUG": "true", "DJANGO_SECRET_KEY": "check", "DATABASE_STATEMENT_TIMEOUT_MS": "120000"}
    for k in ("AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY", "AWS_SESSION_TOKEN"): env.pop(k, None)
    t = time.time(); r = subprocess.run([sys.executable, "manage.py", "migrate", "--noinput"], cwd="backend", env=env, capture_output=True, text=True)
    say("upgrade trial", "passed" if not r.returncode else "failed", r.stdout.count("... OK"), "changes,", round(time.time() - t), "s", "" if not r.returncode else re.sub(r"\([^)]*\)=\([^)]*\)", "(hidden)", r.stderr.strip().splitlines()[-1])[:250].replace(H, "HOST"))
    if r.returncode: say("  at", [l.strip() for l in r.stdout.splitlines() if "Applying" in l][-1:])
finally:
    pg(ADMIN + "/postgres", "psql", "-Xq", "-c", "drop database if exists amaris_upgrade_check with (force)", ok=False)
    sql(ADMIN + "/postgres", f"revoke {ROLE} from {m['username']}")
    say("databases on the live server", sql(ADMIN + "/postgres", "select string_agg(datname, ' ') from pg_database where not datistemplate and datname<>'rdsadmin'"))
    subprocess.run(["docker", "rm", "-f", "ref"], capture_output=True)
