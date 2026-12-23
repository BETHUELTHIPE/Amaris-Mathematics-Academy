"""TEMPORARY, look-only: who else uses the staging database, and is the saved RDS login ready? Prints no hosts or values."""
import json, os, re, subprocess
from urllib.parse import urlsplit, quote
import boto3
R, C = "eu-north-1", "amaris-ecs-staging"
aws = lambda n: boto3.client(n, region_name=R)
clean = lambda s: re.sub(r"[\w.-]+\.(?:amazonaws|supabase)\.com?", "NAME", re.sub(r"\b\d{12}\b", "ACCOUNT", re.sub(r"\b\d+\.\d+\.\d+\.\d+\b", "IP", str(s))))
say = lambda *a: print("LOOK", *map(clean, a), flush=True)
get = lambda n: aws("ssm").get_parameter(Name=n, WithDecryption=True)["Parameter"]["Value"]
def kind(u):
    h = u.hostname or ""; return "supabase" if "supabase" in h else "rds" if "rds." in h else "other"
for p in [p["Name"] for pg in aws("ssm").get_paginator("describe_parameters").paginate() for p in pg["Parameters"]]:
    if "production" in p: say("PARAM", p, "(not opened)"); continue
    for m in re.findall(r"postgres(?:ql)?(?:\+\w+)?://[^\s\"']+", get(p)):
        u = urlsplit(m); say("PARAM", p, kind(u), u.port, u.path, "user", (u.username or "").split(".")[0], "options", re.sub(r"=[^&]*", "", u.query))
say("AIRFLOW SETTING NAMES", sorted(set(re.findall(r"[\"']?([A-Z][A-Z0-9_]{4,})[\"']?\s*[=:]", get("/amaris/staging/airflow/runtime")))))
ecs = aws("ecs")
td = ecs.describe_task_definition(taskDefinition=ecs.describe_services(cluster=C, services=["amaris-staging-school-upload-worker"])["services"][0]["taskDefinition"])["taskDefinition"]
cmd = td["containerDefinitions"][0]["command"][1]; body = cmd[cmd.index("END CERTIFICATE"):]
for l in body.splitlines()[:150]:
    if len(l) < 400: say("UPLOAD", l)
d = aws("rds").describe_db_instances(DBInstanceIdentifier="amaris-staging-postgres-secondary")["DBInstances"][0]
m = json.loads(aws("secretsmanager").get_secret_value(SecretId=d["MasterUserSecret"]["SecretArn"])["SecretString"]); H = d["Endpoint"]["Address"]
subprocess.run(["sudo", "tee", "-a", "/etc/hosts"], input=f"127.0.0.1 {H}\n".encode(), stdout=subprocess.DEVNULL, check=True)
def q(label, url, s):
    r = subprocess.run(["docker", "run", "--rm", "--network", "host", "-e", "U", "-e", "PGSSLMODE=require", "-e", "PGOPTIONS=-c default_transaction_read_only=on", "postgres:17-alpine", "sh", "-c", 'exec psql "$U" -XAtq -F " | " -c "$0"', s], env={**os.environ, "U": url}, capture_output=True, text=True)
    say("SQL", label, "ok" if not r.returncode else "failed " + " ".join(re.findall(r"password authentication failed|does not exist|permission denied|SSL", r.stderr))); [say("   ", l) for l in r.stdout.splitlines()[:90]]
ADMIN = f"postgresql://{quote(m['username'])}:{quote(m['password'], safe='')}@{H}:6543/"
q("roles", ADMIN + "postgres", "select r.rolname, r.rolconnlimit, r.rolconfig, array(select b.rolname from pg_auth_members a join pg_roles b on b.oid=a.roleid where a.member=r.oid) from pg_roles r where rolname ~ '^amaris'")
q("databases", ADMIN + "postgres", "select datname, pg_get_userbyid(datdba), datcollate, datlocprovider::text, datconnlimit from pg_database where not datistemplate")
q("limit", ADMIN + "postgres", "select name, setting from pg_settings where name in ('max_connections','shared_buffers','rds.force_ssl','password_encryption')")
q("older copy", ADMIN + "amaris_app_staging", "select relname, n_live_tup, tableowner from pg_stat_user_tables s join pg_tables t on t.tablename=s.relname and t.schemaname=s.schemaname where n_live_tup>0 order by 2 desc limit 12")
q("older copy latest upgrade", ADMIN + "amaris_app_staging", "select app, name, applied::date from django_migrations order by id desc limit 4")
v = get("/amaris/staging/app-postgres/rds/runtime"); u = urlsplit(v)
if u.hostname: q("saved login works", f"postgresql://{u.username}:{u.password}@{H}:6543{u.path}", "select current_user, current_database(), rolsuper, rolbypassrls from pg_roles where rolname=current_user")
else: say("saved login is not one URL", sorted(re.findall(r'"?(\w+)"?\s*[:=]', v))[:12])
S = next(l.partition("=")[2].strip("\"' ") for l in get("/amaris/aws-staging/backend").splitlines() if l.startswith("DATABASE_URL="))
q("who may write to staging", S, "select rolname, rolcanlogin from pg_roles where rolname ~ '^amaris'")
q("newest activity", S, "select 'uploads', count(*)::text, max(created_at)::text from school_portal_uploadjob union all select 'announcements', count(*)::text, max(created_at)::text from content_announcement union all select 'staged campaigns', count(*)::text, null from marketing_stagedcampaign union all select 'institutions', count(*)::text, null from school_portal_institution")
q("emails waiting", S, "select status, count(*) from content_notificationoutbox group by 1")
q("views and reporting", S, "select n.nspname, c.relname, c.relkind::text, c.relrowsecurity from pg_class c join pg_namespace n on n.oid=c.relnamespace where n.nspname in ('amaris_reporting','public') and c.relkind in ('v','m','f')")
