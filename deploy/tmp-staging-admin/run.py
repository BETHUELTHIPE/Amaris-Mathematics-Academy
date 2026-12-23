"""TEMPORARY: create Bethuel's staging admin account from two GitHub environment secrets.

Only the salted hash of a password that passed Django's validators leaves this job,
and only through the private AWS account. Nothing identifying is printed.
"""
import base64, json, os, re, time
import boto3
import django
from django.conf import settings

settings.configure(USE_TZ=True, AUTH_PASSWORD_VALIDATORS=[
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator", "OPTIONS": {"min_length": 12}},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
])
django.setup()
from django.contrib.auth.hashers import make_password
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError

email, password = os.environ["ADMIN_EMAIL"].strip().lower(), os.environ["ADMIN_PASSWORD"]
if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email):
    raise SystemExit("STOP: STAGING_ADMIN_EMAIL is missing or is not an email address")
try:
    validate_password(password)
except ValidationError as exc:
    raise SystemExit(f"STOP: password missing or too weak: {[e.code for e in exc.error_list]}")
payload = base64.b64encode(json.dumps({"email": email, "hash": make_password(password)}).encode()).decode()
print(f"::add-mask::{payload}")
C, S = "amaris-ecs-staging", "amaris-web-staging-stateless"
ecs, ssm = (boto3.client(n, region_name="eu-north-1") for n in ("ecs", "ssm"))
for _ in range(40):  # wait for a release that is switching over
    svc = ecs.describe_services(cluster=C, services=[S])["services"][0]
    if len(svc["deployments"]) == 1 and svc["runningCount"] == svc["desiredCount"]:
        break
    time.sleep(15)
else:
    raise SystemExit("STOP: a staging release is still in progress")
task = ecs.describe_tasks(cluster=C, tasks=ecs.list_tasks(cluster=C, serviceName=S)["taskArns"])["tasks"][0]
box = next(c for c in task["containers"] if c["name"] == "backend")
host = ecs.describe_container_instances(cluster=C, containerInstances=[task["containerInstanceArn"]])["containerInstances"][0]["ec2InstanceId"]
code = base64.b64encode(open("deploy/tmp-staging-admin/inside.py", "rb").read()).decode()
cmd = f"printf '%s' {code} | base64 -d | timeout 70 docker exec -i {box['runtimeId']} python - {payload} 2>&1 | grep -E '^(ADMIN|[A-Za-z.]*Error)' | cut -c1-200"
cid = ssm.send_command(InstanceIds=[host], DocumentName="AWS-RunShellScript", Parameters={"commands": [cmd], "executionTimeout": ["90"]})["Command"]["CommandId"]
r = {}
for _ in range(30):
    time.sleep(3)
    try:
        r = ssm.get_command_invocation(CommandId=cid, InstanceId=host)
    except ssm.exceptions.InvocationDoesNotExist:
        continue
    if r["Status"] not in ("Pending", "InProgress", "Delayed"):
        break
line = re.sub(r"[\w.+-]+@[\w.-]+", "EMAIL", r.get("StandardOutputContent", "").strip())
print(line or f"no answer: {r.get('Status')}")
raise SystemExit(0 if line.startswith("ADMIN ready") else 1)
