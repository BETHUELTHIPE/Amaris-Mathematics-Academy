"""TEMPORARY, look-only: the end of the job worker's start script, and what its running image schedules. Prints no values."""
import base64, re, time, boto3
C = "amaris-ecs-staging"; ecs, ssm = (boto3.client(n, region_name="eu-north-1") for n in ("ecs", "ssm"))
clean = lambda s: re.sub(r"\w+://\S+", "URL", re.sub(r"[\w.-]+\.(?:amazonaws|supabase)\.com?", "NAME", re.sub(r"\b\d{12}\b", "ACCOUNT", re.sub(r"\b\d+\.\d+\.\d+\.\d+\b", "IP", str(s)))))
S = "amaris-staging-singleton-jobs"
v = ecs.describe_services(cluster=C, services=[S])["services"][0]
print("CONSTRAINTS", v["placementConstraints"], v.get("placementStrategy"), v["deploymentConfiguration"], "circuit")
td = ecs.describe_task_definition(taskDefinition=v["taskDefinition"])["taskDefinition"]
print("NET", td["networkMode"], td["runtimePlatform"], td.get("memory"), "volumes", [x["name"] for x in td.get("volumes", [])])
for c in td["containerDefinitions"]:
    print("BOX", c["name"], "readonly", c.get("readonlyRootFilesystem"), "logs", c.get("logConfiguration", {}).get("logDriver"), "dependsOn", c.get("dependsOn"))
    print(clean(c["entryPoint"][2].split("staging_celery.py <<")[1]))
IN = r'''
import os,sys
from pathlib import Path
for p in sorted((x for x in Path("/proc").iterdir() if x.name.isdecimal()),key=lambda x:int(x.name)):
    try:
        if int(p.name)!=os.getpid() and b"celery" in (p/"cmdline").read_bytes():
            e=dict(x.split(b"=",1) for x in (p/"environ").read_bytes().split(b"\0") if b"=" in x)
            if b"DATABASE_URL" in e: break
    except OSError: pass
os.environb.clear(); os.environb.update(e); os.chdir(os.readlink(p/"cwd")); sys.path[:0]=[os.getcwd(),"/tmp"]
os.environ.setdefault("DJANGO_SETTINGS_MODULE","amaris_cms.settings")
import django; django.setup()
from amaris_cms.celery import app
from django.conf import settings
print("OUT schedule",sorted(app.conf.beat_schedule))
print("OUT set",{k:bool(e.get(k.encode())) for k in ("SUPABASE_PROJECT_REF","SUPABASE_URL","PUBLIC_SITE_URL","AWS_RDS_DATABASE_HOST","EMAIL_HOST","EMAIL_HOST_USER","DEFAULT_FROM_EMAIL","ADMIN_CONTACT_EMAIL")},"backend",settings.EMAIL_BACKEND,"site ok",getattr(settings,"PUBLIC_SITE_URL","")[:8])
print("OUT flags",{k:e.get(k.encode(),b"unset").decode() for k in ("SUPABASE_DATABASE_REQUIRED","DATABASE_SSL_REQUIRED","DATABASE_SCHEMA","DJANGO_DEBUG")})
'''
hosts = {h["containerInstanceArn"]: h["ec2InstanceId"] for h in ecs.describe_container_instances(cluster=C, containerInstances=ecs.list_container_instances(cluster=C)["containerInstanceArns"])["containerInstances"]}
def inside(service, box):
    t = ecs.describe_tasks(cluster=C, tasks=ecs.list_tasks(cluster=C, serviceName=service)["taskArns"])["tasks"][0]
    c = next(x for x in t["containers"] if x["name"] == box); i = hosts[t["containerInstanceArn"]]
    b = base64.b64encode(IN.replace('b"celery" in', 'b"%s" in' % (b"celery" if box != "backend" else b"gunicorn").decode()).encode()).decode()
    cid = ssm.send_command(InstanceIds=[i], DocumentName="AWS-RunShellScript", Parameters={"commands": [f"printf '%s' {b} | base64 -d | timeout 50 docker exec -i {c['runtimeId']} python - 2>&1 | grep -E '^OUT|Error' | cut -c1-2500; docker stats --no-stream --format '{{{{.Name}}}} {{{{.MemUsage}}}}' {c['runtimeId']}"], "executionTimeout": ["60"]})["Command"]["CommandId"]
    for _ in range(30):
        time.sleep(2)
        try: r = ssm.get_command_invocation(CommandId=cid, InstanceId=i)
        except ssm.exceptions.InvocationDoesNotExist: continue
        if r["Status"] not in ("Pending", "InProgress", "Delayed"): return r["StandardOutputContent"] or r["Status"]
    return "timed out"
for a in ((S, "celery-worker"), (S, "celery-beat"), ("amaris-web-staging-stateless", "backend")):
    for l in inside(*a).splitlines(): print("IN", a[1], clean(l))
