"""TEMPORARY: move staging's website database from Supabase to a new database on the RDS server staging already has.

Supabase is only read. The website stays online: new copies start on RDS beside the old ones and get visitors only if
nothing was written to Supabase after the copy. Any failure puts the website and jobs back as they were.
Prints no hosts, credentials or rows.
"""
import json, os, re, subprocess, tempfile, time
from pathlib import Path
from urllib.parse import quote, urlsplit
import boto3
import rollout
from rollout import CLUSTER as C, DATABASE as NAME, JOBS, PARAMETER, REGION as R, check, point_at_rds, wait
IMG, JOBSVC, UPSVC = "postgres:17-alpine", "amaris-staging-singleton-jobs", "amaris-staging-school-upload-worker"
say = lambda *a: print("MOVE", *a, flush=True)
aws = lambda n: boto3.client(n, region_name=R)
ecs, ssm = aws("ecs"), aws("ssm")
param = lambda n: ssm.get_parameter(Name=n, WithDecryption=True)["Parameter"]["Value"]
SRC = next(l.partition("=")[2].strip("\"' ") for l in param("/amaris/aws-staging/backend").splitlines() if l.startswith("DATABASE_URL="))
s = urlsplit(SRC); check((s.hostname.endswith(".pooler.supabase.com") and s.username.endswith(".atyhhjwwxgzeurnwayay")) or s.hostname == "db.atyhhjwwxgzeurnwayay.supabase.co", "source")
RT = param(PARAMETER).strip(); u = urlsplit(RT)
check(not u.query and u.username == "amaris_app_staging" and re.fullmatch(r"postgres(ql)?://[^/@\s]+@[^/@\s]+/\w+", RT), "saved RDS login has an unexpected shape")
d = aws("rds").describe_db_instances(DBInstanceIdentifier="amaris-staging-postgres-secondary")["DBInstances"][0]
m = json.loads(aws("secretsmanager").get_secret_value(SecretId=d["MasterUserSecret"]["SecretArn"])["SecretString"]); H = d["Endpoint"]["Address"]
check(u.hostname == H, "saved RDS login is for another server")
say("RDS can be restored to any time up to", str(d["LatestRestorableTime"])[:16])
subprocess.run(["sudo", "tee", "-a", "/etc/hosts"], input=f"127.0.0.1 {H}\n".encode(), stdout=subprocess.DEVNULL, check=True)
ADMIN = f"postgresql://{quote(m['username'])}:{quote(m['password'], safe='')}@{H}:6543"
DST = f"postgresql://{u.username}:{u.password}@{H}:6543/{NAME}"
work = Path(tempfile.mkdtemp()); os.chmod(work, 0o777)
def pg(url, *cmd, ro=False):
    e = {**os.environ, "U": url, "PGSSLMODE": "require", "PGOPTIONS": "-c default_transaction_read_only=on" if ro else ""}
    r = subprocess.run(["docker", "run", "--rm", "--network", "host", "-e", "U", "-e", "PGSSLMODE", "-e", "PGOPTIONS", "-v", f"{work}:/w", IMG, "sh", "-c", 'exec "$@" --dbname="$U"', "sh", *cmd], env=e, capture_output=True, text=True)
    if r.returncode:
        for l in [l for l in r.stderr.splitlines() if "rror" in l][:10]: say("  problem:", re.sub(r"\([^)]*\)=\([^)]*\)", "(hidden)", l).replace(H, "HOST")[:220])
        raise RuntimeError("failed at " + cmd[0])
    return r.stdout
sql = lambda url, q, **k: pg(url, "psql", "-XAtq", "-v", "ON_ERROR_STOP=1", "-c", q, **k).strip()
COUNT = "select json_object_agg(tablename,(xpath('/row/c/text()',query_to_xml(format('select count(*) c from public.%I',tablename),false,true,'')))[1]::text::bigint) from pg_tables where schemaname='public'"
SHAPE = "select json_object_agg(k,n) from (select 'indexes' k,count(*) n from pg_indexes where schemaname='public' union all select 'constraints '||contype::text,count(*) from pg_constraint where connamespace='public'::regnamespace and contype in ('p','f','u','c') group by contype union all select 'columns',count(*) from information_schema.columns where table_schema='public' union all select 'views',count(*) from pg_views where schemaname='amaris_reporting') x"
SEQ = "select json_object_agg(sequencename, coalesce(last_value,0)) from pg_sequences where schemaname='public'"
WRITES = "select json_object_agg(relname, n_tup_ins+n_tup_upd+n_tup_del) from pg_stat_user_tables where schemaname='public'"
J = lambda url, q, **k: json.loads(sql(url, q, **k))
def service(n): return ecs.describe_services(cluster=C, services=[n])["services"][0]
def scale(n, count, **k):
    ecs.update_service(cluster=C, service=n, desiredCount=count, **k)
    wait(n, 300, lambda: (lambda x: x["runningCount"] == count and x["pendingCount"] == 0 and len(x["deployments"]) == 1)(service(n)))
jobs, up = service(JOBSVC), service(UPSVC)
check([(x["desiredCount"], x["runningCount"]) for x in (jobs, up)] == [(1, 1), (1, 1)], "job workers are not in their usual state")
check(jobs["taskDefinition"].endswith(":23") and jobs["deploymentConfiguration"]["maximumPercent"] == 100, "job worker version")
check(sql(ADMIN + "/postgres", f"select count(*) from pg_database where datname='{NAME}'") == "0", "the new database already exists")
td = ecs.describe_task_definition(taskDefinition=jobs["taskDefinition"])["taskDefinition"]
new = {k: v for k, v in td.items() if k in ecs.meta.service_model.operation_model("RegisterTaskDefinition").input_shape.members}
for c in new["containerDefinitions"]: point_at_rds(c, JOBS)
made = switched = False
try:
    scale(UPSVC, 0); scale(JOBSVC, 0); say("background jobs paused")
    print(subprocess.run(["python", "deploy/tmp-rds-move/database_to_s3.py", "staging"], capture_output=True, text=True, check=True).stdout.replace("PASS", "MOVE backup PASS"), flush=True)
    time.sleep(3); start = J(SRC, WRITES, ro=True)
    pg(SRC, "pg_dump", "-Fc", "--no-owner", "--no-acl", "-n", "public", "-n", "amaris_reporting", "-f", "/w/a.dump", ro=True)
    sql(ADMIN + "/postgres", f"grant {u.username} to {m['username']}"); made = True
    sql(ADMIN + "/postgres", f"create database {NAME} owner {u.username}"); sql(ADMIN + "/postgres", f"revoke connect, temporary on database {NAME} from public")
    sql(ADMIN + "/" + NAME, "create extension pg_trgm schema public"); sql(ADMIN + "/" + NAME, f"alter schema public owner to {u.username}")
    toc = subprocess.run(["docker", "run", "--rm", "-v", f"{work}:/w", IMG, "pg_restore", "-l", "/w/a.dump"], capture_output=True, text=True, check=True).stdout.splitlines()
    skip = [l for l in toc if re.search(r" (POLICY|EXTENSION) | SCHEMA - public |COMMENT - (SCHEMA public|EXTENSION)", l)]
    subprocess.run(["sudo", "tee", str(work / "toc")], input="\n".join(l for l in toc if l not in skip).encode(), stdout=subprocess.DEVNULL, check=True)
    t = time.time(); pg(DST, "pg_restore", "-j", "4", "--no-owner", "--no-acl", "--exit-on-error", "-L", "/w/toc", "/w/a.dump"); sql(DST, "analyze"); say("copied in", round(time.time() - t), "seconds; skipped", len(skip), "Supabase-only entries")
    a, b = J(SRC, COUNT, ro=True), J(DST, COUNT); check(a == b, "row counts differ")
    check(J(SRC, SHAPE, ro=True) == J(DST, SHAPE), "structure differs"); check(J(SRC, SEQ, ro=True) == J(DST, SEQ), "number counters differ")
    say("tables", len(b), "rows", sum(b.values()), "all match, structure and number counters too")
    def unchanged():
        now = J(SRC, WRITES, ro=True); moved = sorted(k for k in now if now[k] != start.get(k))
        if moved: say("written to Supabase since the copy:", moved)
        return not moved
    def gate(): check(unchanged(), "someone used the website during the copy; try again")
    rollout.main(gate); switched = True
    say("nothing missed in Supabase" if unchanged() else "CHECK the tables above by hand")
    target = ecs.register_task_definition(**new)["taskDefinition"]["taskDefinitionArn"]
    try: scale(JOBSVC, 1, taskDefinition=target)
    except BaseException:
        ecs.update_service(cluster=C, service=JOBSVC, desiredCount=0); say("background jobs did not start on RDS; left paused"); raise
    time.sleep(30); x = service(JOBSVC); check(x["runningCount"] == 1 and x["taskDefinition"] == target, "jobs did not stay up")
    say("background jobs running on RDS, version", target.rsplit(":", 1)[-1])
    say("website version", service(rollout.SERVICE)["taskDefinition"].rsplit(":", 1)[-1], "upload worker left stopped")
except BaseException:
    # Never run the old jobs beside a website that already moved.
    if not switched and not service(rollout.SERVICE)["taskDefinition"].endswith(rollout.OLD_REVISION):
        say("STOPPED: the website moved but a later check failed; background jobs stay paused")
    elif not switched:
        ecs.update_service(cluster=C, service=JOBSVC, desiredCount=1, taskDefinition=jobs["taskDefinition"]); ecs.update_service(cluster=C, service=UPSVC, desiredCount=1, taskDefinition=up["taskDefinition"])
        if made:
            try: sql(ADMIN + "/postgres", f"drop database if exists {NAME} with (force)")
            except BaseException: say("the unused new database is still on RDS")
        say("put back: website and jobs use Supabase as before")
    raise
finally:
    try: made and sql(ADMIN + "/postgres", f"revoke {u.username} from {m['username']}")
    except BaseException: say("one temporary permission is left")
    subprocess.run(["sudo", "rm", "-rf", str(work)])
