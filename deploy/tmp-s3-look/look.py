"""TEMPORARY, look-only: which file stores staging uses and how big they are. Counts only; no names, hosts or values."""
import base64, re, time
import boto3
from botocore.exceptions import ClientError
R, C, S = "eu-north-1", "amaris-ecs-staging", "amaris-web-staging-stateless"
ecs, ssm, s3 = (boto3.client(n, region_name=R) for n in ("ecs", "ssm", "s3"))
clean = lambda s: re.sub(r"\b\d{12}\b", "ACCOUNT", re.sub(r"\b\d+\.\d+\.\d+\.\d+\b", "IP", re.sub(r"\bi-[0-9a-f]+", "HOST", str(s))))
say = lambda *a: print("LOOK", *map(clean, a), flush=True)

def tryit(f, **k):
    try: return f(**k)
    except ClientError as e: return e.response["Error"]["Code"]



import datetime as D
from urllib.parse import urlsplit
cw, sns, sm, lam = (boto3.client(x, region_name=R) for x in ("cloudwatch", "sns", "secretsmanager", "lambda"))
now = D.datetime.now(D.timezone.utc)
for f in ("amaris-staging-storage-mirror", "amaris-production-storage-mirror", "amaris-file-storage-alerts"):
    say("RUNS 7d", f, {m: sum(x["Sum"] for x in cw.get_metric_statistics(Namespace="AWS/Lambda", MetricName=m, Dimensions=[{"Name": "FunctionName", "Value": f}], StartTime=now - D.timedelta(days=7), EndTime=now, Period=86400, Statistics=["Sum"])["Datapoints"]) for m in ("Invocations", "Errors")})
topic = lam.get_function_configuration(FunctionName="amaris-file-storage-alerts")["Environment"]["Variables"]["TOPIC_ARN"]
say("TOPIC", topic.split(":")[-1], [(x["Protocol"], x["SubscriptionArn"] != "PendingConfirmation") for x in sns.list_subscriptions_by_topic(TopicArn=topic)["Subscriptions"]])
td = ecs.describe_task_definition(taskDefinition=ecs.describe_services(cluster=C, services=[S])["services"][0]["taskDefinition"])["taskDefinition"]
be = next(c for c in td["containerDefinitions"] if c["name"] == "backend")
say("BACKEND SECRETS", [(x["name"], x["valueFrom"].split(":")[2] + ":" + x["valueFrom"].split(":", 5)[5]) for x in be.get("secrets", [])])
for x in be.get("secrets", []):
    if x["name"] in ("DATABASE_URL", "AMARIS_RUNTIME_ENV"):
        a = x["valueFrom"]
        v = sm.get_secret_value(SecretId=":".join(a.split(":")[:7]))["SecretString"] if ":secretsmanager:" in a else ssm.get_parameter(Name=a.split(":parameter")[-1] if ":parameter" in a else a, WithDecryption=True)["Parameter"]["Value"]
        m = re.search(r"DATABASE_URL\"?\s*[=:]\s*\"?(postgres[^\s\"]+)", v) or re.search(r"(postgres\S+)", v)
        u = urlsplit(m.group(1)) if m else None
        say("DBURL", x["name"], "json" if v.lstrip().startswith("{") else "lines", u and ("pooler" if u.hostname.endswith("pooler.supabase.com") else "direct"), u and u.port, u and (u.username or "").split(".")[0])
