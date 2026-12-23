"""TEMPORARY: copy the staging database into a new, separate, short-lived database on RDS, check it, then remove it.

Staging's own database is only read. The databases already on RDS are not opened. Prints no hosts, credentials or rows.
"""
import json, os, re, secrets, subprocess, sys, tempfile, time
from pathlib import Path
from urllib.parse import quote, urlsplit
import boto3
R, NAME, IMG = "eu-north-1", "amaris_web_rehearsal", "postgres:17-alpine"
say = lambda *a: print("MOVE", *a, flush=True)
aws = lambda n: boto3.client(n, region_name=R)
lines = aws("ssm").get_parameter(Name="/amaris/aws-staging/backend", WithDecryption=True)["Parameter"]["Value"].splitlines()
val = lambda k: next((l.partition("=")[2].strip("\"' ") for l in lines if l.startswith(k + "=")), "")
SRC = val("DATABASE_URL"); u = urlsplit(SRC)
assert (u.hostname.endswith(".pooler.supabase.com") and u.username.endswith(".atyhhjwwxgzeurnwayay")) or u.hostname == "db.atyhhjwwxgzeurnwayay.supabase.co"
say("staging schema setting", val("DATABASE_SCHEMA") or "unset")
d = aws("rds").describe_db_instances(DBInstanceIdentifier="amaris-staging-postgres-secondary")["DBInstances"][0]
m = json.loads(aws("secretsmanager").get_secret_value(SecretId=d["MasterUserSecret"]["SecretArn"])["SecretString"])
HOST, PW = d["Endpoint"]["Address"], secrets.token_urlsafe(30)
for x in (HOST, PW, m["password"], SRC): print("::add-mask::" + x)
subprocess.run(["sudo", "tee", "-a", "/etc/hosts"], input=f"127.0.0.1 {HOST}\n".encode(), stdout=subprocess.DEVNULL, check=True)
ADMIN = f"postgresql://{quote(m['username'])}:{quote(m['password'], safe='')}@{HOST}:6543"
DST = f"postgresql://{NAME}:{PW}@{HOST}:6543/{NAME}"
work = Path(tempfile.mkdtemp())
def pg(url, *cmd, ro=False, inp=None, ok=True):
    e = {**os.environ, "U": url, "PGSSLMODE": "require", "PGOPTIONS": "-c default_transaction_read_only=on" if ro else ""}
    r = subprocess.run(["docker", "run", "--rm", "-i", "--network", "host", "-e", "U", "-e", "PGSSLMODE", "-e", "PGOPTIONS", "-v", f"{work}:/w", IMG, "sh", "-c", 'exec "$@" --dbname="$U"', "sh", *cmd], env=e, input=inp, capture_output=True, text=True)
    if r.returncode and ok:
        for l in [l for l in r.stderr.splitlines() if "ERROR" in l or "error" in l][:12]: say("  problem:", re.sub(r"\([^)]*\)=\([^)]*\)", "(hidden)", l)[:220])
        raise SystemExit("MOVE failed at " + cmd[0])
    return r.stdout
sql = lambda url, s, **k: pg(url, "psql", "-XAtq", "-v", "ON_ERROR_STOP=1", "-c", s, **k).strip()
COUNT = """select json_object_agg(schemaname||'.'||tablename,(xpath('/row/c/text()',query_to_xml(format('select count(*) c from %I.%I',schemaname,tablename),false,true,'')))[1]::text::bigint) from pg_tables where schemaname in ('public','amaris_assistant')"""
SHAPE = """select json_object_agg(k,n) from (select 'indexes' k,count(*) n from pg_indexes where schemaname in ('public','amaris_assistant') union all select 'constraints '||contype::text,count(*) from pg_constraint where connamespace in ('public'::regnamespace,'amaris_assistant'::regnamespace) and contype in ('p','f','u','c') group by contype union all select 'triggers',count(*) from pg_trigger t join pg_class c on c.oid=tgrelid where not tgisinternal and c.relnamespace in ('public'::regnamespace,'amaris_assistant'::regnamespace) union all select 'columns',count(*) from information_schema.columns where table_schema in ('public','amaris_assistant')) x"""
SEQ = "select json_object_agg(schemaname||'.'||sequencename, coalesce(last_value,0)) from pg_sequences where schemaname in ('public','amaris_assistant')"
def clean():
    pg(ADMIN + "/postgres", "psql", "-Xq", "-c", f"drop database if exists {NAME} with (force)", ok=False)
    pg(ADMIN + "/postgres", "psql", "-Xq", "-c", f"drop role if exists {NAME}", ok=False)
try:
    assert sql(ADMIN + "/postgres", f"select count(*) from pg_database where datname='{NAME}'") == "0", "already exists"
    say("strict row rules", sql(SRC, "select count(*) from pg_class where relforcerowsecurity and relnamespace in ('public'::regnamespace,'amaris_assistant'::regnamespace)", ro=True))
    t0 = time.time(); before = json.loads(sql(SRC, COUNT, ro=True)); shape = json.loads(sql(SRC, SHAPE, ro=True)); seq = json.loads(sql(SRC, SEQ, ro=True)); t1 = time.time()
    pg(SRC, "pg_dump", "-Fc", "--no-owner", "--no-acl", "-n", "public", "-n", "amaris_assistant", "-f", "/w/a.dump", ro=True); t2 = time.time()
    sql(ADMIN + "/postgres", f"create role {NAME} login password '{PW}'"); sql(ADMIN + "/postgres", f"grant {NAME} to {m['username']}")
    sql(ADMIN + "/postgres", f"create database {NAME} owner {NAME}"); sql(ADMIN + "/postgres", f"revoke connect on database {NAME} from public")
    sql(ADMIN + "/" + NAME, "create extension pg_trgm schema public"); sql(ADMIN + "/" + NAME, f"alter schema public owner to {NAME}")
    toc = subprocess.run(["docker", "run", "--rm", "-v", f"{work}:/w", IMG, "pg_restore", "-l", "/w/a.dump"], capture_output=True, text=True, check=True).stdout.splitlines()
    skip = [l for l in toc if re.search(r" (POLICY|EXTENSION|COMMENT - EXTENSION) | SCHEMA - public |COMMENT - SCHEMA public", l)]
    subprocess.run(["sudo", "tee", str(work / "toc")], input="\n".join(l for l in toc if l not in skip).encode(), stdout=subprocess.DEVNULL, check=True)
    say("left for the switch:", len(skip), "access rules and extension entries")
    t3 = time.time(); pg(DST, "pg_restore", "--no-owner", "--no-acl", "--exit-on-error", "-L", "/w/toc", "/w/a.dump"); sql(DST, "analyze"); t4 = time.time()
    got = json.loads(sql(DST, COUNT)); shape2 = json.loads(sql(DST, SHAPE)); seq2 = json.loads(sql(DST, SEQ)); after = json.loads(sql(SRC, COUNT, ro=True))
    bad = [k for k in before if not min(before[k], after.get(k, before[k])) <= got.get(k, -1) <= max(before[k], after.get(k, before[k]))]
    say("tables", len(before), "copied", len(got), "rows", sum(before.values()), "copied", sum(got.values()), "different", bad)
    say("structure same", shape == shape2, {k: (shape[k], shape2.get(k)) for k in shape if shape[k] != shape2.get(k)}, shape)
    say("number counters same", sum(seq[k] == seq2.get(k) for k in seq), "of", len(seq))
    say("seconds: copy out", round(t2 - t1, 1), "load into RDS", round(t4 - t3, 1), "one full count", round(t1 - t0, 1), "size", sql(DST, "select pg_size_pretty(pg_database_size(current_database()))"))
    ref = {k: val(k) for k in ()}
    env = {**os.environ, "DATABASE_URL": DST, "DATABASE_SSL_REQUIRED": "true", "DATABASE_SCHEMA": "public", "SUPABASE_DATABASE_REQUIRED": "true", "AWS_RDS_DATABASE_HOST": HOST, "DJANGO_DEBUG": "true", "DJANGO_SECRET_KEY": "rehearsal"}
    for k in ("AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY", "AWS_SESSION_TOKEN", "SUPABASE_PROJECT_REF"): env.pop(k, None)
    code = """
import django; django.setup()
from django.db import connection, transaction
from django.apps import apps
from django.test import Client
from django.db.migrations.executor import MigrationExecutor
from django.conf import settings
settings.ALLOWED_HOSTS=['*']
e=MigrationExecutor(connection); print('MOVE app waiting changes', [m.name for m,_ in e.migration_plan(e.loader.graph.leaf_nodes()) if m.app_label!='assistant_history'])
with connection.cursor() as c: c.execute('select current_database(), ssl from pg_stat_ssl where pid=pg_backend_pid()'); print('MOVE app connected', c.fetchone())
n=bad=0
for m in apps.get_models():
    if m._meta.app_label in ('assistant_history','celery_history') or not m._meta.managed: continue
    try:
        with transaction.atomic(): list(m._default_manager.all()[:20])
        n+=1
    except Exception as x: bad+=1; print('MOVE model', m.__name__, type(x).__name__)
print('MOVE app read', n, 'kinds of record, failed', bad)
from django.contrib.auth import get_user_model
U=get_user_model()
try:
    with transaction.atomic():
        U.objects.create_user('rds-rehearsal-check', 'x@example.test', 'x'); assert U.objects.filter(username='rds-rehearsal-check').exists(); raise KeyError
except KeyError: print('MOVE app write and undo ok', not U.objects.filter(username='rds-rehearsal-check').exists())
c=Client()
for p in ('/health/live/','/api/v1/courses/','/api/v1/announcements/','/api/v1/','/admin/login/'):
    try: print('MOVE app page', p, c.get(p, secure=True).status_code)
    except Exception as x: print('MOVE app page', p, type(x).__name__)
"""
    env["DJANGO_SETTINGS_MODULE"] = "amaris_cms.settings"
    r = subprocess.run([sys.executable, "-c", code], cwd="backend", env=env, capture_output=True, text=True)
    print("\n".join(l for l in r.stdout.splitlines() if l.startswith("MOVE")), flush=True)
    if r.returncode: say("app check failed", r.stderr.strip().splitlines()[-1][:200].replace(HOST, "HOST"))
finally:
    clean()
    say("rehearsal copy removed", sql(ADMIN + "/postgres", f"select (select count(*) from pg_database where datname='{NAME}')+(select count(*) from pg_roles where rolname='{NAME}')") == "0")
    subprocess.run(["sudo", "rm", "-rf", str(work)])
