import ipaddress
import os
import re
import signal
import ssl
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import HTTPSHandler, HTTPRedirectHandler, build_opener

import boto3
from botocore.exceptions import ClientError

# Release only the verified student-support images to the existing staging web service.
ACCOUNT = "110156539003"
CLUSTER = "amaris-ecs-staging"
WEB = "amaris-web-staging-stateless"
JOBS = "amaris-staging-singleton-jobs"
AIRFLOW = "amaris-staging-airflow-private"
BASE_ID = "amaris-staging-admin-native-monitoring-full-candidate:7"
BASE_IMAGES = {
    "backend": "sha256:64295c4c8be7ccb37f334d092cadbf1caf248091ea7e82cfb1b99954c5eadfdf",
    "frontend": "sha256:a290f913d7a6e10533085cf0ee27cae1d03c851d2398518fb0b313198fde62f6",
}
REPO = "amaris-staging-frontend"
ORIGIN = "51.20.206.175"
candidates = {name: os.environ[f"SUPPORT_{name.upper()}_DIGEST"] for name in BASE_IMAGES}
for name, digest in candidates.items():
    assert re.fullmatch("sha256:[0-9a-f]{64}", digest) and digest != BASE_IMAGES[name]
registry = f"{ACCOUNT}.dkr.ecr.eu-north-1.amazonaws.com/{REPO}"
assert boto3.client("sts").get_caller_identity()["Account"] == ACCOUNT
ecs, alb, ssm, ecr = [boto3.client(s) for s in ("ecs", "elbv2", "ssm", "ecr")]
assert "ContinueServiceDeployment" in ecs.meta.service_model.operation_names

def services():
    result = ecs.describe_services(cluster=CLUSTER, services=[WEB, JOBS, AIRFLOW])
    assert not result["failures"]
    return {s["serviceName"]: s for s in result["services"]}

def tasks():
    ids = ecs.list_tasks(cluster=CLUSTER, serviceName=WEB, desiredStatus="RUNNING")["taskArns"]
    if not ids:
        return []
    return ecs.describe_tasks(cluster=CLUSTER, tasks=ids)["tasks"]

def wait(reason, seconds, check):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        value = check()
        if value:
            return value
        time.sleep(6)
    raise TimeoutError(reason)

def ip(task):
    address, = [
        d["value"] for a in task["attachments"] if a["type"] == "ElasticNetworkInterface" and a["status"] == "ATTACHED"
        for d in a["details"] if d["name"] == "privateIPv4Address"
    ]
    assert ipaddress.ip_address(address).is_private
    return address

def web_history():
    return ecs.list_service_deployments(cluster=CLUSTER, service=WEB, maxResults=10)["serviceDeployments"]

svc = services()
initial = svc[WEB]
previous = initial["taskDefinition"]
assert previous.endswith("/" + BASE_ID)
cfg = initial["deploymentConfiguration"]
assert initial["deploymentController"]["type"] == "ECS" and cfg["strategy"] == "BLUE_GREEN"
assert cfg["alarms"]["enable"] and cfg["alarms"]["rollback"]
bake = cfg["bakeTimeInMinutes"]
assert 1 <= bake <= 10
hook_cfg, = [h for h in cfg["lifecycleHooks"] if h.get("targetType") == "PAUSE" and
             "POST_TEST_TRAFFIC_SHIFT" in h["lifecycleStages"]]
assert hook_cfg["timeoutConfiguration"]["action"] == "ROLLBACK"
recent = web_history()
assert recent[0]["status"] in {"SUCCESSFUL", "ROLLBACK_SUCCESSFUL"}
assert any(deploy["status"] == "ROLLBACK_SUCCESSFUL" for deploy in recent), "No verified native rollback history"
scaling = boto3.client("application-autoscaling").describe_scalable_targets(
    ServiceNamespace="ecs", ResourceIds=[f"service/{CLUSTER}/{WEB}"],
    ScalableDimension="ecs:service:DesiredCount",
)
assert not scaling["ScalableTargets"]
assert [row["type"] for row in initial["placementConstraints"]] == ["distinctInstance"]
lb, = initial["loadBalancers"]
a = lb["advancedConfiguration"]
assert lb["containerName"] == "cms" and lb["containerPort"] == 8080
public_rule, test_rule = a["productionListenerRule"], a["testListenerRule"]
assert public_rule != test_rule

def group(rule):
    item, = alb.describe_rules(RuleArns=[rule])["Rules"]
    action, = [x for x in item["Actions"] if x["Type"] == "forward"]
    if "ForwardConfig" not in action:
        return action["TargetGroupArn"]
    g, = [x["TargetGroupArn"] for x in action["ForwardConfig"]["TargetGroups"] if x.get("Weight", 1) > 0]
    return g

def healthy_targets(tg):
    return {
        row["Target"]["Id"]
        for row in alb.describe_target_health(TargetGroupArn=tg)["TargetHealthDescriptions"]
        if row["TargetHealth"]["State"] == "healthy" and row["Target"]["Port"] == 8080
    }

oldgroup = group(public_rule)
newgroup, = {lb["targetGroupArn"], a["alternateTargetGroupArn"]} - {oldgroup}

def stable(td, count):
    current = services()
    now = current[WEB]
    for dependent in (JOBS, AIRFLOW):
        assert current[dependent]["taskDefinition"] == svc[dependent]["taskDefinition"]
        assert current[dependent]["desiredCount"] == svc[dependent]["desiredCount"]
        if current[dependent]["runningCount"] != svc[dependent]["runningCount"]:
            return False
    if (now["taskDefinition"], now["desiredCount"], now["runningCount"], now["pendingCount"]) != (td, count, count, 0):
        return False
    if len(now["deployments"]) != 1 or now["deployments"][0].get("rolloutState") != "COMPLETED":
        return False
    rows = tasks()
    if len(rows) != count or len({t["containerInstanceArn"] for t in rows}) != count:
        return False
    return all(t["taskDefinitionArn"] == td and t["healthStatus"] == "HEALTHY" for t in rows)

class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *a, **kw):
        return None

def check_login_redirect(response):
    if response.status in (302, 303, 307, 308):
        assert "/login" in response.headers["Location"]
    else:
        assert response.status == 200
        body = response.read(1024 * 1024).decode(errors="replace")
        assert re.search(r"(?:NEXT_REDIRECT|http-equiv=.refresh.).{0,150}/login", body, re.IGNORECASE)

def public_smoke(require_new=False):
    # Existing temporary stage IP has no trusted matching certificate. Only anonymous GETs;
    # no usernames, passwords, cookies or sensitive records cross this connection.
    client = build_opener(NoRedirect(), HTTPSHandler(context=ssl._create_unverified_context()))
    endpoints = [("/health/live/", 200), ("/login", 200), ("/admin/monitoring/student-workflows/", 302)]
    if require_new:
        endpoints.extend([
            ("/api/student-support", 401),
            ("/api/v1/student/support/", 401),
        ])
    for route, expected in endpoints:
        try:
            with client.open(f"https://{ORIGIN}{route}", timeout=8) as response:
                code, loc = response.status, response.headers.get("Location", "")
        except HTTPError as response:
            code, loc = response.code, response.headers.get("Location", "")
        assert code == expected, (route, code)
        if expected == 302:
            assert "/admin/login/" in loc
    if require_new:
        try:
            with client.open(f"https://{ORIGIN}/dashboard/complaint-or-suggestion", timeout=8) as response:
                check_login_redirect(response)
        except HTTPError as response:
            check_login_redirect(response)

assert stable(previous, 2)
print("Verified two healthy staging replicas on the pinned previous revision.")
assert healthy_targets(oldgroup) == {ip(t) for t in tasks()}
public_smoke()
old = ecs.describe_task_definition(taskDefinition=previous)["taskDefinition"]
old_images = {c["name"]: c["image"] for c in old["containerDefinitions"]}
assert all(old_images[name] == f"{registry}@{digest}" for name, digest in BASE_IMAGES.items())
assert {x["name"]: x["memory"] for x in old["containerDefinitions"]} == {"backend": 8192, "frontend": 4096, "cms": 64}
assert all(x["logConfiguration"]["logDriver"] == "awslogs" for x in old["containerDefinitions"])
for digest in candidates.values():
    ecr.describe_images(repositoryName=REPO, imageIds=[{"imageDigest": digest}])
# Keep the original family, values and roles while updating both application images.
registration_fields = ecs.meta.service_model.operation_model("RegisterTaskDefinition").input_shape.members
args = {k: v for k,v in old.items() if k in registration_fields}
for container in args["containerDefinitions"]:
    if container["name"] in candidates:
        container["image"] = f'{registry}@{candidates[container["name"]]}'
target = ecs.register_task_definition(**args)["taskDefinition"]["taskDefinitionArn"]
assert target != previous
probe_code = Path("probe.py").read_text()

def real_probe(row, deadline):
    containers = {container["name"]: container for container in row["containers"]}
    for name, digest in candidates.items():
        assert containers[name]["imageDigest"] == digest
    backend = containers["backend"]
    assert re.fullmatch("[0-9a-f]{64}", backend["runtimeId"])
    target_host, = ecs.describe_container_instances(cluster=CLUSTER, containerInstances=[row["containerInstanceArn"]])["containerInstances"]
    assert target_host["agentConnected"]
    instance = target_host["ec2InstanceId"]
    code = f"set -eu\ntimeout --kill-after=2 95 docker exec -i {backend['runtimeId']} python - <<'PY_PROBE'\n{probe_code}\nPY_PROBE"
    command = ssm.send_command(InstanceIds=[instance], DocumentName="AWS-RunShellScript",
                              TimeoutSeconds=115, Parameters={"commands":[code],"executionTimeout":["105"]},
                              Comment="Private synthetic student support workflow on staging candidate only")["Command"]["CommandId"]
    while datetime.now(timezone.utc) + timedelta(seconds=10) < deadline:
        try:
            result = ssm.get_command_invocation(CommandId=command, InstanceId=instance)
        except ssm.exceptions.InvocationDoesNotExist:
            time.sleep(2)
            continue
        if result["Status"] not in ("Pending", "InProgress", "Delayed"):
            if result["Status"] != "Success":
                error = result.get("StandardErrorContent", "")
                print("Stage probe failed:", result["Status"], [
                    token for token in ("AssertionError", "OperationalError", "InsufficientPrivilege", "TemplateSyntaxError")
                    if token in error
                ])
            assert result["Status"] == "Success"
            assert "STUDENT_SUPPORT_PRIVATE_STAGING_GATE_PASSED" in result["StandardOutputContent"]
            return
        time.sleep(2)
    raise TimeoutError("private stage gate")

before = None
deployment = None
scaled = False

def interrupt(sig, frame):
    raise RuntimeError("Rollout interrupted; restore staging replicas")

signal.signal(signal.SIGINT, interrupt)
signal.signal(signal.SIGTERM, interrupt)

def find_owned():
    global deployment
    new = [h for h in web_history() if h["serviceDeploymentArn"] not in before]
    if not new:
        return None
    item, = new
    arn = item["serviceDeploymentArn"]
    d, = ecs.describe_service_deployments(serviceDeploymentArns=[arn])["serviceDeployments"]
    assert d["serviceArn"] == initial["serviceArn"] and d["clusterArn"] == initial["clusterArn"]
    rev, = ecs.describe_service_revisions(serviceRevisionArns=[d["targetServiceRevision"]["arn"]])["serviceRevisions"]
    assert rev["taskDefinition"] == target
    deployment = arn
    return d

def gate():
    d = find_owned()
    if not d:
        return False
    assert d["status"] not in {"FAILED", "ROLLBACK_IN_PROGRESS", "ROLLBACK_SUCCESSFUL", "STOPPED"}
    if d["lifecycleStage"] != "POST_TEST_TRAFFIC_SHIFT":
        return False
    hooks = [h for h in d.get("lifecycleHookDetails", []) if h["targetType"] == "PAUSE" and h["status"] == "AWAITING_ACTION"]
    if not hooks:
        return False
    h, = hooks
    assert h["timeoutAction"] == "ROLLBACK"
    assert h["expiresAt"] - datetime.now(timezone.utc) > timedelta(seconds=120)
    row, = [t for t in tasks() if t["taskDefinitionArn"] == target]
    assert row["healthStatus"] == "HEALTHY"
    assert group(public_rule) == oldgroup and group(test_rule) == newgroup
    assert healthy_targets(newgroup) == {ip(row)}
    real_probe(row, h["expiresAt"])
    fresh = find_owned()
    assert fresh["lifecycleStage"] == "POST_TEST_TRAFFIC_SHIFT" and group(public_rule) == oldgroup
    match, = [x for x in fresh["lifecycleHookDetails"] if x["hookId"] == h["hookId"]]
    assert match["status"] == "AWAITING_ACTION"
    assert len([t for t in tasks() if t["taskArn"] == row["taskArn"] and t["healthStatus"] == "HEALTHY"]) == 1
    ecs.continue_service_deployment(serviceDeploymentArn=deployment, hookId=h["hookId"], action="CONTINUE")
    print("Private test gate passed before staging traffic shift.")
    return True

try:
    scaled = True
    ecs.update_service(cluster=CLUSTER, service=WEB, desiredCount=1)
    wait("one healthy original stage replica", 360, lambda: stable(previous, 1))
    print("One healthy original replica is serving while the candidate starts.")
    public_smoke()
    before = {d["serviceDeploymentArn"] for d in web_history()}
    ecs.update_service(cluster=CLUSTER, service=WEB, taskDefinition=target)
    wait("private candidate acceptance under native rollback", 800, gate)
    def baked():
        d = find_owned()
        assert d["status"] not in {"FAILED", "ROLLBACK_IN_PROGRESS", "ROLLBACK_SUCCESSFUL", "STOPPED"}
        if d.get("lifecycleStage") == "BAKE_TIME":
            assert group(public_rule) == newgroup
            public_smoke(require_new=True)
        return stable(target, 1) and group(public_rule) == newgroup
    wait("completed native blue-green bake", bake*60 + 430, baked)
    print("Blue-green bake passed; restoring both staging replicas.")
    ecs.update_service(cluster=CLUSTER, service=WEB, desiredCount=2)
    wait("two healthy staging replicas restored", 650, lambda: stable(target, 2))
    for t in tasks():
        real_probe(t, datetime.now(timezone.utc)+timedelta(seconds=126))
    public_smoke(require_new=True)
    assert services()[WEB]["deploymentConfiguration"] == cfg
    print("STUDENT_SUPPORT_ECS_STAGING_ROLLOUT_VERIFIED", target.rsplit("/",1)[1])
    print("TWO_HEALTHY_STAGING_WEB_REPLICAS; POSTGRESQL MIGRATION AND PRIVATE SUPPORT VERIFIED")
except BaseException:
    if scaled:
        row = services()[WEB]
        if before is not None and row["taskDefinition"] != previous:
            state = find_owned()
            assert state is not None, "Concurrent or unknown state, do not start a new rollout"
            if state["status"] in {"PENDING","IN_PROGRESS","ROLLBACK_REQUESTED","ROLLBACK_IN_PROGRESS"}:
                if state["status"] in {"PENDING","IN_PROGRESS"}:
                    ecs.stop_service_deployment(serviceDeploymentArn=deployment, stopType="ROLLBACK")
                wait("rollback to last known healthy staging revision", 690, lambda: stable(previous,1))
            elif state["status"] != "SUCCESSFUL":
                wait("previous staging revision after failed deployment", 500, lambda: stable(previous,1))
        restore = services()[WEB]["taskDefinition"]
        assert restore in {previous,target}
        ecs.update_service(cluster=CLUSTER, service=WEB, desiredCount=2)
        wait("restore both staging replicas after interruption", 620, lambda: stable(restore,2))
        print("TWO_STAGING_REPLICAS_RESTORED_AFTER_ABORT", restore.rsplit("/",1)[1])
    raise
