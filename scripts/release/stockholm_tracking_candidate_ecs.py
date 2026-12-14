"""Privately start the tracking candidate pair on idle Stockholm capacity."""
import json
import os
import re
import subprocess
import time

REGION = "eu-north-1"
ACCOUNT = "110156539003"
CLUSTER = "amaris-ecs-staging"
SERVICE = "amaris-web-staging-stateless"
REPO = "amaris-staging-frontend"
REGISTRY = f"{ACCOUNT}.dkr.ecr.{REGION}.amazonaws.com"
ACTIVE = "sha256:520f374e326f0a436258d8b2ce408966310490aad36a9f9bb65da8589726b1cd"
ROLLBACK = "sha256:8c6327f29b7472f8401708fafcb2da900cf911a20d85138428fc0e36e39a3af7"
FRONTEND = "sha256:ed26fbbe92e56f97e75dbcd064605951a731ace3a34145230124c0431fcdd2e6"
BACKEND_RUN = """python -c 'import django; assert django.get_version()=="5.2.20"'
python manage.py check --verbosity 0
python manage.py shell -c 'from django.conf import settings; assert not settings.SCHOOLS_PORTAL_ENABLED'
python manage.py migrate --noinput --verbosity 0
python manage.py test school_portal.test_student_operations school_portal.test_tutor_operations school_portal.test_weekly_reports --verbosity 0 --noinput
python manage.py runserver 127.0.0.1:8000 --noreload &
pid=$!
trap 'kill -TERM "$pid" 2>/dev/null || true; wait "$pid" 2>/dev/null || true; exit 0' TERM INT
wait "$pid"
"""
FRONTEND_RUN = r"""test "$(node -p 'process.arch')" = arm64
test -r /app/.output/server/index.mjs
cd /app
HOST=127.0.0.1 NITRO_HOST=127.0.0.1 PORT=3000 NITRO_PORT=3000 node .output/server/index.mjs &
pid=$!
trap 'kill "$pid" 2>/dev/null || true' EXIT
node -e '
const endpoints = [
 ["backend","http://127.0.0.1:8000/health/ready/","ready"],
 ["frontend","http://127.0.0.1:3000/health/ready","ok"]
];
(async()=>{const stop=Date.now()+130000;let last=[];
do{
 last=await Promise.all(endpoints.map(async ([name,url,expected])=>{
 try{const r=await fetch(url,{redirect:"manual",signal:AbortSignal.timeout(3000)});
 if(!r.ok)return [name,r.status,false];
 const p=await r.json();
 return [name,r.status,p.status===expected];
 }catch(e){return [name,e.cause?.code || e.name,false];}
 }));
 if(last.every(x=>x[2])){
   const r=await fetch("http://127.0.0.1:3000/",{redirect:"manual",signal:AbortSignal.timeout(15000)});
   if(r.status===200 && (await r.text()).includes("Amaris")){
     console.log("PRIVATE_ECS_PAIRED_PARITY_READY_AND_HOME_OK",JSON.stringify(last));process.exitCode=42;return;
   }
   console.log("PAIR_SYNTHETIC_HOME_STATUS",r.status);process.exit(1);
 }
 await new Promise(r=>setTimeout(r,1000));
}while(Date.now()<stop);
console.log("PAIR_HEALTH_TIMEOUT",JSON.stringify(last));process.exit(1);
})().catch(e=>{console.log("PAIR_SMOKE_ERROR",e.cause?.code||e.name);process.exit(1)});'"""


def aws(*args):
    result = subprocess.run(["aws", "--region", REGION, *args, "--output", "json"],
                            capture_output=True, text=True, timeout=35)
    if result.returncode:
        reason = re.search(r"\(([^()]{1,80})\)", result.stderr)
        raise RuntimeError(f"{args[0]} {args[1]} failed: {reason.group(1) if reason else 'AWS request rejected'}")
    return json.loads(result.stdout) if result.stdout.strip() else {}


def image(digest):
    return f"{REGISTRY}/{REPO}@{digest}"


def main():
    assert os.environ.get("AWS_REGION") == REGION
    assert aws("sts", "get-caller-identity")["Account"] == ACCOUNT
    service, = aws("ecs", "describe-services", "--cluster", CLUSTER, "--services", SERVICE)["services"]
    assert service["runningCount"] == service["desiredCount"] == 2 and service["pendingCount"] == 0
    active = aws("ecs", "describe-task-definition", "--task-definition", service["taskDefinition"])["taskDefinition"]
    containers = {d["name"]: d for d in active["containerDefinitions"]}
    assert containers["backend"]["image"] == image(ACTIVE) and containers["frontend"]["image"] == image(FRONTEND)
    assert active["networkMode"] == "awsvpc"
    network = service["networkConfiguration"]["awsvpcConfiguration"]
    assert network["subnets"] and network["securityGroups"]
    execution_role = active["executionRoleArn"]
    assert execution_role.startswith(f"arn:aws:iam::{ACCOUNT}:role/")
    logging = containers["backend"]["logConfiguration"]
    assert logging["logDriver"] == "awslogs"
    group = logging["options"]["awslogs-group"]
    assert logging["options"].get("awslogs-region", REGION) == REGION
    for digest in (ROLLBACK, FRONTEND):
        confirmed, = aws("ecr", "describe-images", "--repository-name", REPO,
                         "--image-ids", "imageDigest=" + digest)["imageDetails"]
        assert confirmed["imageDigest"] == digest
    arns = aws("ecs", "list-container-instances", "--cluster", CLUSTER,
               "--status", "ACTIVE")["containerInstanceArns"]
    assert arns, "No existing staging host connected"
    hosts = aws("ecs", "describe-container-instances", "--cluster", CLUSTER,
                "--container-instances", *arns)["containerInstances"]
    idle = []
    for host in hosts:
        cpu_mem = {r["name"]: r.get("integerValue", 0) for r in host["remainingResources"]}
        attrs = {a["name"]: a.get("value") for a in host["attributes"]}
        if (host["agentConnected"] and host["runningTasksCount"] == host["pendingTasksCount"] == 0
            and attrs.get("ecs.cpu-architecture") == "arm64"
            and cpu_mem.get("MEMORY", 0) >= 12288 and cpu_mem.get("CPU", 0) >= 1024):
            idle.append(host["containerInstanceArn"])
    assert idle, "No idle existing Stockholm ARM64 host with 12 GiB; no task started"
    seq = re.sub(r"[^0-9]", "", os.environ.get("GITHUB_RUN_ID", "")) or "manual"
    task = None
    definition = None
    prefix = f"tracking-canary-{seq}"
    markers = []
    try:
        cfg = {
            "family":"amaris-staging-tracking-private-candidate-pair",
            "executionRoleArn":execution_role, "networkMode":"awsvpc",
            "requiresCompatibilities":["EC2"],
            "runtimePlatform":{"cpuArchitecture":"ARM64","operatingSystemFamily":"LINUX"},
            "containerDefinitions":[],
            "tags":[{"key":"Environment","value":"staging"},{"key":"Scope","value":"isolated-tracking-candidate"}],
        }
        for name, digest, command, memory, env in (
            ("backend", ROLLBACK, BACKEND_RUN, 8192, {
                "DJANGO_DEBUG":"true","SUPABASE_DATABASE_REQUIRED":"false",
                "DATABASE_URL":"sqlite:////tmp/rollback-pair-fixture.sqlite3","SCHOOLS_PORTAL_ENABLED":"false",
                "DJANGO_SECRET_KEY":"isolated-rollback-synthetic-only",
                "AMARIS_OTEL_ENABLED":"false","DJANGO_ALLOWED_HOSTS":"127.0.0.1,localhost",
                "EMAIL_BACKEND":"django.core.mail.backends.locmem.EmailBackend",
            }),
            ("frontend", FRONTEND, FRONTEND_RUN, 4096, {
                "CMS_API_URL":"http://127.0.0.1:8000/api/v1",
            }),
        ):
            cfg["containerDefinitions"].append({
                "name":name, "image":image(digest), "essential":name=="frontend", "cpu":512, "memory":memory,
                "entryPoint":["/bin/sh","-ec"], "command":[command],
                "environment":[{"name":k,"value":v} for k,v in env.items()],
                "logConfiguration":{"logDriver":"awslogs","options":{
                    "awslogs-group":group,"awslogs-region":REGION,"awslogs-stream-prefix":prefix,
                }},
            })
        definition=aws("ecs","register-task-definition","--cli-input-json",json.dumps(cfg))[
            "taskDefinition"]["taskDefinitionArn"]
        response=aws("ecs","start-task","--cluster",CLUSTER,"--task-definition",definition,
                     "--container-instances",idle[0],"--started-by",prefix[:32],
                     "--network-configuration",json.dumps({"awsvpcConfiguration":{
                         "subnets":network["subnets"],"securityGroups":network["securityGroups"],
                         "assignPublicIp":"DISABLED"}}))
        assert not response.get("failures"), "Idle-host pair placement rejected"
        task,=[t["taskArn"] for t in response["tasks"]]
        for _ in range(34):
            description,=aws("ecs","describe-tasks","--cluster",CLUSTER,"--tasks",task)["tasks"]
            if description["lastStatus"]=="STOPPED":
                break
            time.sleep(7)
        else:
            raise RuntimeError("Isolated pair test timed out")
        codes={c["name"]:c.get("exitCode") for c in description["containers"]}
        print("PAIR_CONTAINER_EXIT_CODES",codes,flush=True)
        for name in ("frontend","backend"):
            stream=f"{prefix}/{name}/{task.rsplit('/',1)[-1]}"
            try:
                log=aws("logs","get-log-events","--log-group-name",group,"--log-stream-name",stream,"--limit","22")
                for event in log.get("events",[]):
                    message=event["message"]
                    if re.fullmatch(r"(?s)(PRIVATE_ECS_PAIRED_PARITY_READY_AND_HOME_OK|PAIR_HEALTH_TIMEOUT|PAIR_SYNTHETIC_HOME_STATUS|PAIR_SMOKE_ERROR)[ a-zA-Z0-9_\[\]\".,:-]*",message):
                        markers.append(message)
                        print(message,flush=True)
                    elif name=="backend" and re.match(r"^[A-Za-z]*(Error|Exception):",message):
                        print("PAIR_BACKEND_ERROR_CLASS",message.split(":",1)[0],flush=True)
            except RuntimeError as exc:
                print("PAIR_LOG_READ_UNAVAILABLE",name,str(exc),flush=True)
        # Code 42 is reached only after both exact health responses and the
        # rendered Amaris homepage pass. ECS reports this directly even when
        # CloudWatch log visibility is delayed or the runner lacks read access.
        assert codes.get("frontend")==42, "Paired HTTP checks did not return their success sentinel"
        assert codes.get("backend")==0, "Rollback backend did not stop cleanly"
        print("PAIR_READINESS_AND_HOME_CONFIRMED_BY_ECS_EXIT_SENTINEL", flush=True)
    finally:
        if task:
            try:
                aws("ecs","stop-task","--cluster",CLUSTER,"--task",task,
                    "--reason","End isolated rollback-pair rehearsal")
            except RuntimeError:
                print("Check ephemeral-task cleanup",flush=True)
        if definition:
            aws("ecs","deregister-task-definition","--task-definition",definition)
    after,=aws("ecs","describe-services","--cluster",CLUSTER,"--services",SERVICE)["services"]
    assert after["taskDefinition"]==service["taskDefinition"] and after["runningCount"]==2
    print("PRIVATE_ECS_TRACKING_CANDIDATE_VERIFIED_WITHOUT_ALB_CHANGE",flush=True)


if __name__=="__main__":
    main()
