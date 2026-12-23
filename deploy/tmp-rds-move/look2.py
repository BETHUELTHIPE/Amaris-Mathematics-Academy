"""TEMPORARY, look-only: what already uses the RDS server, and where the live site and its database are."""
import ipaddress, json, os, re, socket, subprocess, time, urllib.request
import boto3
clean = lambda s: re.sub(r"[\w.-]+\.(?:amazonaws|supabase)\.com?", "NAME", re.sub(r"\b\d{12}\b", "ACCOUNT", re.sub(r"\b\d+\.\d+\.\d+\.\d+\b", "IP", str(s))))
say = lambda *a: print("LOOK", *map(clean, a), flush=True)
R = "eu-north-1"
rds, sm = boto3.client("rds", region_name=R), boto3.client("secretsmanager", region_name=R)
d = rds.describe_db_instances(DBInstanceIdentifier="amaris-staging-postgres-secondary")["DBInstances"][0]
cred = json.loads(sm.get_secret_value(SecretId=d["MasterUserSecret"]["SecretArn"])["SecretString"])
env = {**os.environ, "PGHOST": "127.0.0.1", "PGPORT": "6543", "PGUSER": cred["username"], "PGPASSWORD": cred["password"], "PGSSLMODE": "require", "PGOPTIONS": "-c default_transaction_read_only=on"}
def q(db, label, sql):
    r = subprocess.run(["docker", "run", "--rm", "--network", "host", *[x for k in ("PGHOST", "PGPORT", "PGUSER", "PGPASSWORD", "PGSSLMODE", "PGOPTIONS") for x in ("-e", k)], "postgres:17-alpine", "psql", "-XAtq", "-F", " | ", "-d", db, "-c", sql], env=env, capture_output=True, text=True)
    say("SQL", db, label, "ok" if not r.returncode else "failed"); [say("   ", l) for l in r.stdout.splitlines()[:60]]; return r.stdout.split("\n")
q("postgres", "server", "select current_setting('server_version'), current_setting('max_connections'), current_setting('rds.force_ssl')")
q("postgres", "roles", "select rolname, rolcanlogin, rolcreatedb from pg_roles where rolname !~ '^(pg_|rds)' order by 1")
q("postgres", "connected", "select datname, usename, application_name, count(*) from pg_stat_activity where datname is not null group by 1,2,3")
for db in [x for x in q("postgres", "databases", "select datname from pg_database where not datistemplate and datname<>'rdsadmin'") if x]:
    q(db, "tables", "select pg_size_pretty(pg_database_size(current_database())), schemaname, count(*), sum(n_live_tup) from pg_stat_user_tables group by schemaname")
ranges = json.load(urllib.request.urlopen("https://ip-ranges.amazonaws.com/ip-ranges.json", timeout=20))["ipv6_prefixes"]
for name, ref in (("live", "epkcuseloinygkakxxdu"), ("staging", "atyhhjwwxgzeurnwayay")):
    try:
        ip = ipaddress.ip_address(json.load(urllib.request.urlopen(urllib.request.Request(f"https://dns.google/resolve?name=db.{ref}.supabase.co&type=AAAA"), timeout=20))["Answer"][-1]["data"])
        say("DATABASE REGION", name, sorted({p["region"] for p in ranges if ip in ipaddress.ip_network(p["ipv6_prefix"])}))
    except Exception as x: say("DATABASE REGION", name, type(x).__name__)
class Stay(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a): return None
for base, paths in (("https://amaris-mathematics-academy-live-students.onrender.com", ("/", "/login")), ("https://amaris-production-web.onrender.com", ("/health/ready/", "/health/dependencies/", "/health/live/")), ("https://amaris-mathematics-academy.bethuelthipe.chatgpt.site", ("/",))):
    for p in paths:
        t = time.time()
        try: r = urllib.request.build_opener(Stay).open(base + p, timeout=75); code, body, h = r.status, r.read(600), r.headers
        except urllib.error.HTTPError as x: code, body, h = x.code, x.read(300), x.headers
        except Exception as x: say("SITE", base, p, type(x).__name__); continue
        say("SITE", base, p, code, round(time.time() - t, 1), "s", h.get("server"), h.get("x-render-origin-server"), h.get("x-render-routing"), h.get("last-modified"), body.decode(errors="replace")[:300].replace("\n", " ") if "health" in p or code != 200 else "")
say("DONE")
