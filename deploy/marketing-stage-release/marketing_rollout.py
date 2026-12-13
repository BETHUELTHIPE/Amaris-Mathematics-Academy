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

# Approved by Bethuel for this single staging release, after exact image gates.
ACCOUNT = "110156539003"
CLUSTER = "amaris-ecs-staging"
WEB = "amaris-web-staging-stateless"
JOBS = "amaris-staging-singleton-jobs"
AIRFLOW = "amaris-staging-airflow-private"
BASE_ID = "amaris-staging-admin-native-monitoring-full-candidate:6"
BASE_DIGEST = "sha256:9a7837c86212aeb80ef667d3493773f49b2eaa36e667a4f2baadeb995a9ee1d5"
REPO = "amaris-staging-frontend"
ORIGIN = "51.20.206.175"
candidate = os.environ["MARKETING_IMAGE_DIGEST"]
assert re.fullmatch("sha256:[0-9a-f]{64}", candidate) and candidate != BASE_DIGEST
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

def public_smoke(require_new=False):
    # Existing temporary stage IP has no trusted matching certificate. Only anonymous GETs;
    # no usernames, passwords, cookies or sensitive records cross this connection.
    client = build_opener(NoRedirect(), HTTPSHandler(context=ssl._create_unverified_context()))
    endpoints = [("/health/live/", 200), ("/login", 200), ("/admin/monitoring/student-workflows/", 302)]
    if require_new:
        endpoints.append(("/admin/marketing/campaignbrief/", 302))
    for route, expected in endpoints:
        try:
            with client.open(f"https://{ORIGIN}{route}", timeout=8) as response:
                code, loc = response.status, response.headers.get("Location", "")
        except HTTPError as response:
            code, loc = response.code, response.headers.get("Location", "")
        assert code == expected, (route, code)
        if expected == 302:
            assert "/admin/login/" in loc

assert stable(previous, 2)
assert healthy_targets(oldgroup) == {ip(t) for t in tasks()}
public_smoke()
old = ecs.describe_task_definition(taskDefinition=previous)["taskDefinition"]
orig_backend, = [x for x in old["containerDefinitions"] if x["name"] == "backend"]
assert orig_backend["image"] == f"{registry}@{BASE_DIGEST}"
assert {x["name"]: x["memory"] for x in old["containerDefinitions"]} == {"backend": 8192, "frontend": 4096, "cms": 64}
assert all(x["logConfiguration"]["logDriver"] == "awslogs" for x in old["containerDefinitions"])
ecr.describe_images(repositoryName=REPO, imageIds=[{"imageDigest": candidate}])
# Keep the original family/values/roles. Only the backend artifact changes.
registration_fields = ecs.meta.service_model.operation_model("RegisterTaskDefinition").input_shape.members
args = {k: v for k,v in old.items() if k in registration_fields}
for container in args["containerDefinitions"]:
    if container["name"] == "backend":
        container["image"] = f"{registry}@{candidate}"
target = ecs.register_task_definition(**args)["taskDefinition"]["taskDefinitionArn"]
assert target != previous
probe_code = Path("marketing_live_probe.py").read_text()

def real_probe(row, deadline):
    backend, = [c for c in row["containers"] if c["name"] == "backend"]
    assert backend["imageDigest"] == candidate and re.fullmatch("[0-9a-f]{64}", backend["runtimeId"])
    target_host, = ecs.describe_container_instances(cluster=CLUSTER, containerInstances=[row["containerInstanceArn"]])["containerInstances"]
    assert target_host["agentConnected"]
    instance = target_host["ec2InstanceId"]
    code = f"set -eu\ntimeout --kill-after=2 70 docker exec -i {backend['runtimeId']} python - <<'PY_PROBE'\n{probe_code}\nPY_PROBE"
    command = ssm.send_command(InstanceIds=[instance], DocumentName="AWS-RunShellScript",
                              TimeoutSeconds=90, Parameters={"commands":[code],"executionTimeout":["76"]},
                              Comment="Private synthetic marketing workflow on staging candidate only")["Command"]["CommandId"]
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
            assert "MARKETING_STAGING_PRIVATE_WORKFLOW_PASSED" in result["StandardOutputContent"]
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
    assert h["expiresAt"] - datetime.now(timezone.utc) > timedelta(seconds=95)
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
    ecs.update_service(cluster=CLUSTER, service=WEB, desiredCount=2)
    wait("two healthy staging replicas restored", 650, lambda: stable(target, 2))
    for t in tasks():
        real_probe(t, datetime.now(timezone.utc)+timedelta(seconds=110))
    public_smoke(require_new=True)
    assert services()[WEB]["deploymentConfiguration"] == cfg
    print("MARKETING_DRAFTS_ECS_STAGING_ROLLOUT_VERIFIED", target.rsplit("/",1)[1])
    print("TWO_HEALTHY_WEB_REPLICAS; NO CAMPAIGN PUBLISHED; PRODUCTION UNCHANGED")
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
