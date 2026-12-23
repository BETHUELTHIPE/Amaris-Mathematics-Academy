"""TEMPORARY, look-only: what the RDS move starts from. Prints no hosts, accounts, credentials or rows."""
import datetime as dt, os, re, subprocess
import boto3
R = "eu-north-1"
clean = lambda s: re.sub(r"[\w.-]+\.(?:amazonaws|supabase)\.com?", "NAME", re.sub(r"arn:aws\S+[/:]", "", re.sub(r"\b\d{12}\b", "ACCOUNT", re.sub(r"\b\d+\.\d+\.\d+\.\d+\b", "IP", str(s)))))
say = lambda *a: print("LOOK", *map(clean, a), flush=True)
def part(name, f):
    try: f()
    except Exception as x: say("PART", name, type(x).__name__, getattr(x, "response", {}).get("Error", {}).get("Code"))
rds, cw, ec2, ssm, sm = (boto3.client(n, region_name=R) for n in ("rds", "cloudwatch", "ec2", "ssm", "secretsmanager"))
def databases():
    for region in ("eu-north-1", "eu-central-1", "eu-west-1", "us-east-1", "af-south-1"):
        try: rows = boto3.client("rds", region_name=region).describe_db_instances()["DBInstances"]
        except Exception as x: say("REGION", region, type(x).__name__); continue
        say("REGION", region, len(rows), "databases")
        for d in rows:
            say("DB", d["DBInstanceIdentifier"], {k: d.get(k) for k in ("DBInstanceStatus", "Engine", "EngineVersion", "DBInstanceClass", "AllocatedStorage", "MaxAllocatedStorage", "StorageType", "MultiAZ", "PubliclyAccessible", "BackupRetentionPeriod", "StorageEncrypted", "DeletionProtection", "IAMDatabaseAuthenticationEnabled", "PerformanceInsightsEnabled", "MonitoringInterval", "DBName", "CACertificateIdentifier")}, "created", str(d.get("InstanceCreateTime"))[:10], "replica of", bool(d.get("ReadReplicaSourceDBInstanceIdentifier")), "replicas", len(d.get("ReadReplicaDBInstanceIdentifiers", [])), "managed password", bool(d.get("MasterUserSecret")), "tags", d.get("TagList"))
            if region != R: continue
            end = dt.datetime.now(dt.timezone.utc)
            for m in ("DatabaseConnections", "CPUUtilization", "FreeStorageSpace", "FreeableMemory"):
                p = cw.get_metric_statistics(Namespace="AWS/RDS", MetricName=m, Dimensions=[{"Name": "DBInstanceIdentifier", "Value": d["DBInstanceIdentifier"]}], StartTime=end - dt.timedelta(days=14), EndTime=end, Period=86400, Statistics=["Maximum", "Average"])["Datapoints"]
                say("  METRIC", m, [(str(x["Timestamp"])[:10], round(x["Maximum"], 1), round(x["Average"], 2)) for x in sorted(p, key=lambda x: x["Timestamp"])])
            vpc = d["DBSubnetGroup"]["VpcId"]
            groups = [g["VpcSecurityGroupId"] for g in d["VpcSecurityGroups"]]
            for g in ec2.describe_security_groups(GroupIds=groups)["SecurityGroups"]:
                say("  FIREWALL", g["GroupName"], [(p.get("FromPort"), "world" if any(r["CidrIp"] == "0.0.0.0/0" for r in p["IpRanges"]) else len(p["IpRanges"]), [x["GroupId"] for x in p["UserIdGroupPairs"]]) for p in g["IpPermissions"]])
            hosts = [i for r in ec2.describe_instances(Filters=[{"Name": "instance-state-name", "Values": ["running"]}])["Reservations"] for i in r["Instances"]]
            for i in hosts:
                say("  SERVER", next((t["Value"] for t in i.get("Tags", []) if t["Key"] == "Name"), "?"), i["InstanceType"], "same network", i["VpcId"] == vpc, "groups", [g["GroupId"] for g in i["SecurityGroups"]])
def networks():
    ecs = boto3.client("ecs", region_name=R)
    for a in ecs.get_paginator("list_services").paginate(cluster="amaris-ecs-staging").build_full_result()["serviceArns"]:
        s = ecs.describe_services(cluster="amaris-ecs-staging", services=[a])["services"][0]
        td = ecs.describe_task_definition(taskDefinition=s["taskDefinition"])["taskDefinition"]
        nets = s.get("networkConfiguration", {}).get("awsvpcConfiguration", {})
        say("SERVICE", s["serviceName"], s["runningCount"], s["taskDefinition"], td["networkMode"], "groups", nets.get("securityGroups"))
        for c in td["containerDefinitions"]:
            say("  BOX", c["name"], "env names", [e["name"] for e in c.get("environment", []) if re.search("DATABASE|SUPABASE|POSTGRES|RDS|SCHEMA|PG", e["name"])], "secret names", [(x["name"], x["valueFrom"].split(":")[-1][:80]) for x in c.get("secrets", [])], "env files", len(c.get("environmentFiles", [])))
def settings():
    say("PARAMETERS", [p["Name"] for pg in ssm.get_paginator("describe_parameters").paginate() for p in pg["Parameters"]])
    say("SECRETS", [x["Name"] for pg in sm.get_paginator("list_secrets").paginate() for x in pg["SecretList"]])
    lines = ssm.get_parameter(Name="/amaris/aws-staging/backend", WithDecryption=True)["Parameter"]["Value"].splitlines()
    say("BACKEND SETTING NAMES", [l.split("=")[0] for l in lines if re.match(r"(SUPABASE|DATABASE|AWS_RDS|AMARIS_ASSISTANT|AIRFLOW|AMARIS_CELERY|PG|CELERY)", l)])
    url = next(l.partition("=")[2].strip("\"' ") for l in lines if l.startswith("DATABASE_URL="))
    extra = next((l.partition("=")[2].strip("\"' ") for l in lines if l.startswith("AMARIS_ASSISTANT_DATABASE_URL=")), "")
    from urllib.parse import urlsplit
    say("MAIN", "supabase" if "supabase" in urlsplit(url).hostname else "other", urlsplit(url).port, "ASSISTANT", ("supabase" if "supabase" in (urlsplit(extra).hostname or "") else "other") if extra else "unset", "same server", bool(extra) and urlsplit(extra).hostname == urlsplit(url).hostname)
    env = {**os.environ, "U": url, "PGSSLMODE": "require", "PGOPTIONS": "-c default_transaction_read_only=on -c statement_timeout=60000"}
    def q(label, sql):
        r = subprocess.run(["docker", "run", "--rm", "-e", "U", "-e", "PGSSLMODE", "-e", "PGOPTIONS", "postgres:17-alpine", "sh", "-c", 'exec psql "$U" -XAtq -F " | " -c "$0"', sql], env=env, capture_output=True, text=True)
        say("SQL", label, "ok" if not r.returncode else "failed")
        for l in r.stdout.splitlines()[:140]: say("   ", l)
    q("version", "select current_setting('server_version'), pg_size_pretty(pg_database_size(current_database())), current_setting('TimeZone'), (select datcollate||' '||datctype||' '||pg_encoding_to_char(encoding)||' '||datlocprovider from pg_database where datname=current_database())")
    q("extensions", "select extname, extversion, extnamespace::regnamespace from pg_extension order by 1")
    q("schemas", "select n.nspname, count(*) filter (where c.relkind in ('r','p')), pg_size_pretty(coalesce(sum(pg_total_relation_size(c.oid)) filter (where c.relkind in ('r','p')),0)) from pg_namespace n left join pg_class c on c.relnamespace=n.oid where n.nspname !~ '^pg_|information' group by 1 order by 1")
    q("links into sign-in tables", "select conrelid::regclass, confrelid::regclass from pg_constraint where contype='f' and confrelid::regclass::text ~ '^(auth|storage)\\.' and conrelid::regclass::text !~ '^(auth|storage)\\.'")
    q("rules on public tables", "select tablename, policyname, roles from pg_policies where schemaname not in ('auth','storage')")
    q("public functions", "select p.oid::regprocedure, p.prosecdef from pg_proc p where pronamespace='public'::regnamespace and not exists (select 1 from pg_depend d where d.objid=p.oid and d.deptype='e')")
    q("triggers on sign-in tables", "select tgrelid::regclass, tgname, tgfoid::regproc from pg_trigger where not tgisinternal and tgrelid::regclass::text ~ '^auth\\.'")
    q("who is connected", "select usename, application_name, state, count(*) from pg_stat_activity where datname=current_database() group by 1,2,3")
    q("last migration", "select app, max(name) from django_migrations group by 1 order by 1")
    q("tables without a migration owner", "select relname, reltuples::bigint, relrowsecurity from pg_class where relnamespace='public'::regnamespace and relkind='r' and relname !~ '^(content|django|auth|assistant|marketing)_' order by 1")
for n, f in (("databases", databases), ("networks", networks), ("settings", settings)): part(n, f)
say("DONE")
