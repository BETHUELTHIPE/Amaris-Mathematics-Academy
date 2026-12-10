"""Roll the one approved sealed backend to staging, preserving rollback and the singleton worker."""
import copy
import os
from pathlib import Path
import re
import shlex
import sys
import time
import urllib.request

import boto3
from botocore.exceptions import ClientError

import staging_post_test_gate as gate

ACCOUNT = "110156539003"
REGION = "eu-north-1"
CLUSTER = "amaris-ecs-staging"
WEB = "amaris-web-staging-stateless"
JOBS = "amaris-staging-singleton-jobs"
WEB_BASE = "amaris-ecs-staging-alb-web:40"
JOBS_BASE = "amaris-ecs-staging-singleton-jobs:15"
REPO = "amaris-staging-frontend"
REV = "3c4ba0533d57bb11d436b2b831b6ede009097812"
IMAGE_ID = "sha256:3fc8d7baea3d960e4c3b3440ed03be5ddb8ad188d754c530b3ba812513530100"
DIGEST = "sha256:950c4501a1ba8c62391275e589e442b53e837dfb024a7119bb129f1e8e072d58"
IMAGE = f"{ACCOUNT}.dkr.ecr.{REGION}.amazonaws.com/{REPO}@{DIGEST}"
ORIGIN = "https://16.171.164.5"
TAG = "AmarisApprovedStagingBackendRetry"
MARKER = f"{int(os.environ['GITHUB_RUN_ID'])}-{int(os.environ['GITHUB_RUN_ATTEMPT'])}"
ecs = boto3.client("ecs", region_name=REGION)
ec2 = boto3.client("ec2", region_name=REGION)
ecr = boto3.client("ecr", region_name=REGION)
alb = boto3.client("elbv2", region_name=REGION)
ssm = boto3.client("ssm", region_name=REGION)


def need(ok, why):
    if not ok:
        raise RuntimeError(why)


def service(name):
    r = ecs.describe_services(cluster=CLUSTER, services=[name], include=["TAGS"])
    need(not r.get("failures") and len(r.get("services", [])) == 1, "Expected exact staging service")
    s = r["services"][0]
    need(s["serviceName"] == name and s["status"] == "ACTIVE", "Unexpected ECS service state")
    return s


def marker(s):
    return next((tag["value"] for tag in s.get("tags", []) if tag["key"] == TAG), None)


def revision(s):
    return s["taskDefinition"].rsplit("/", 1)[-1]


def taskdef(ref):
    return ecs.describe_task_definition(taskDefinition=ref)["taskDefinition"]


def tasks(name):
    arns = ecs.list_tasks(cluster=CLUSTER, serviceName=name, desiredStatus="RUNNING")["taskArns"]
    return ecs.describe_tasks(cluster=CLUSTER, tasks=arns)["tasks"] if arns else []


def services_deployments():
    return ecs.list_service_deployments(cluster=CLUSTER, service=WEB, maxResults=10)["serviceDeployments"]


def resource_headroom():
    arns = ecs.list_container_instances(cluster=CLUSTER, status="ACTIVE")["containerInstanceArns"]
    need(len(arns) == 2, "Expected only the two original ECS hosts")
    hosts = ecs.describe_container_instances(cluster=CLUSTER, containerInstances=arns)["containerInstances"]
    result = []
    for h in hosts:
        need(h["agentConnected"], "Existing staging host is not connected")
        row = ec2.describe_instances(InstanceIds=[h["ec2InstanceId"]])["Reservations"][0]["Instances"][0]
        limit = ec2.describe_instance_types(InstanceTypes=[row["InstanceType"]])["InstanceTypes"][0]["NetworkInfo"]["MaximumNetworkInterfaces"]
        free = limit - len(row["NetworkInterfaces"])
        resources = {r["name"]: r["integerValue"] for r in h["remainingResources"] if r["name"] in ("CPU", "MEMORY")}
        result.append((free, resources.get("CPU", 0), resources.get("MEMORY", 0)))
    return result


def healthy(name, count, ref=None, expected_names=()):
    s = service(name)
    ts = tasks(name)
    if s["runningCount"] != count or s["pendingCount"] or len(ts) != count:
        return False
    if ref and revision(s) != ref.rsplit("/", 1)[-1]:
        return False
    for t in ts:
        if t["lastStatus"] != "RUNNING" or t["healthStatus"] != "HEALTHY":
            return False
        if ref and t["taskDefinitionArn"].rsplit("/", 1)[-1] != ref.rsplit("/", 1)[-1]:
            return False
        if expected_names:
            by_name = {c["name"]: c for c in t["containers"]}
            for n in expected_names:
                c = by_name.get(n) or {}
                if c.get("imageDigest") != DIGEST or c.get("lastStatus") != "RUNNING":
                    return False
    return True


def wait(check, seconds, message):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if check():
            return
        time.sleep(8)
    raise RuntimeError(message)


def prepare(task, names):
    names = set(names)
    keep = ecs.meta.service_model.operation_model("RegisterTaskDefinition").input_shape.members
    new = {k: copy.deepcopy(v) for k, v in task.items() if k in keep and k != "tags"}
    found = set()
    for c in new["containerDefinitions"]:
        if c["name"] not in names:
            continue
        found.add(c["name"])
        c["image"] = IMAGE
        env = c.setdefault("environment", [])
        env[:] = [v for v in env if v["name"] != "RELEASE_GIT_SHA"]
        env.append({"name": "RELEASE_GIT_SHA", "value": REV})
        # Existing wrapper exports can shadow the task-level variable.
        for key in ("entryPoint", "command"):
            for i, fragment in enumerate(c.get(key, [])):
                rewritten, replacements = re.subn(
                    r"(?m)^([ \t]*export[ \t]+RELEASE_GIT_SHA=)[a-f0-9]{40}(?=[ \t]*(?:$|;))",
                    lambda m: m.group(1) + REV,
                    fragment,
                )
                need(len(re.findall(r"(?m)^[ \t]*(?:export[ \t]+)?RELEASE_GIT_SHA[ \t]*=", fragment)) == replacements,
                     "Unrecognized release SHA assignment in task wrapper")
                c[key][i] = rewritten
    need(found == names, "Unexpected set of backend containers")
    return ecs.register_task_definition(**new)["taskDefinition"]["taskDefinitionArn"]


def public_smoke():
    for suffix in ("/health/live/", "/health/ready/", "/api/v1/settings/"):
        with urllib.request.urlopen(ORIGIN + suffix, timeout=15) as page:
            need(page.status == 200 and page.url.startswith(ORIGIN + "/"), "Unexpected public staging smoke result")


def restore_jobs(ref):
    j = service(JOBS)
    need(marker(j) == MARKER, "Worker pause marker changed; do not alter another rollout")
    current = revision(j)
    if j["desiredCount"] != 1 or current != ref.rsplit("/", 1)[-1]:
        ecs.update_service(cluster=CLUSTER, service=JOBS, taskDefinition=ref, desiredCount=1)


def abandon_web(arn, expected_task, service_arn, cluster_arn):
    if not arn:
        return
    state = gate.deployment(ecs, arn)
    if state["status"] in {"PENDING", "IN_PROGRESS"}:
        gate.owned_revision(ecs, state, service_arn, cluster_arn, expected_task)
        ecs.stop_service_deployment(serviceDeploymentArn=arn, stopType="ROLLBACK")
        print("Requested native rollback of only this approved staging deployment ARN.", flush=True)
    elif state["status"] == "SUCCESSFUL" and not healthy(WEB, 2, WEB_BASE):
        raise RuntimeError("Completed deployment requires reviewed baseline recovery; no second deployment started")


def smoke_candidates(rows, seconds):
    end = time.monotonic() + seconds
    refs = [r["containerInstanceArn"] for r in rows]
    hosts = ecs.describe_container_instances(cluster=CLUSTER, containerInstances=refs)
    need(not hosts.get("failures") and len(hosts["containerInstances"]) == 2, "Cannot resolve both original ECS hosts")
    resolved = {h["containerInstanceArn"]: h["ec2InstanceId"] for h in hosts["containerInstances"]}
    script = Path(__file__).with_name("staging_candidate_get_smoke.sh").read_text()
    pending = {}
    for row in rows:
        need(end - time.monotonic() > 24, "Insufficient hook time for bounded GET probes")
        instance = resolved[row["containerInstanceArn"]]
        task = row["taskArn"].rsplit("/", 1)[-1]
        need(re.fullmatch(r"i-[a-f0-9]{17}", instance) and re.fullmatch(r"[a-f0-9]{32}", task),
             "Private probe host or task ID shape changed")
        args = "set -- " + " ".join(shlex.quote(value) for value in (task, REV, DIGEST))
        reply = ssm.send_command(InstanceIds=[instance], DocumentName="AWS-RunShellScript",
            Comment="Read-only GET smoke on an exact green Amaris ECS task",
            TimeoutSeconds=30, Parameters={"commands": [args, script], "executionTimeout": ["22"]})
        pending[reply["Command"]["CommandId"]] = instance
    while pending and time.monotonic() < end:
        for command, instance in list(pending.items()):
            try:
                reply = ssm.get_command_invocation(CommandId=command, InstanceId=instance)
            except ClientError as e:
                if e.response["Error"]["Code"] == "InvocationDoesNotExist":
                    continue
                raise
            status = reply["Status"]
            if status == "Success":
                need("PASS_STAGING_CANDIDATE_GETS" in reply.get("StandardOutputContent", "").splitlines(),
                     "Candidate smoke did not emit its explicit success marker")
                del pending[command]
            elif status not in {"Pending", "InProgress", "Delayed"}:
                raise RuntimeError("The exact green GET smoke failed; see the bounded SSM invocation")
        if pending:
            time.sleep(2)
    need(not pending, "Exact green GET smoke did not complete before the gate deadline")


def verify_artifact():
    need(boto3.client("sts", region_name=REGION).get_caller_identity()["Account"] == ACCOUNT, "Wrong AWS account")
    rows = ecr.batch_get_image(registryId=ACCOUNT, repositoryName=REPO, imageIds=[{"imageDigest": DIGEST}])["images"]
    import json
    need(len(rows) == 1 and json.loads(rows[0]["imageManifest"])["config"]["digest"] == IMAGE_ID, "ECR digest does not match the sealed package")


def deploy():
    verify_artifact()
    w, j = service(WEB), service(JOBS)
    need(revision(w) == WEB_BASE and revision(j) == JOBS_BASE, "Staging task baseline changed; no rollout started")
    need(healthy(WEB, 2, WEB_BASE) and healthy(JOBS, 1, JOBS_BASE), "Expected healthy 2 web + 1 job singleton")
    need(marker(j) is None, "Another worker pause is marked; no rollout started")
    config = w["deploymentConfiguration"]
    need(config.get("strategy") == "BLUE_GREEN" and config.get("alarms", {}).get("enable") and config["alarms"].get("rollback"), "Native blue-green rollback alarms must be enabled")
    need("ContinueServiceDeployment" in ecs.meta.service_model.operation_names,
         "AWS SDK cannot act on the native PAUSE hook; no rollout started")
    pauses = [h for h in config.get("lifecycleHooks", []) if h.get("targetType") == "PAUSE"
              and gate.STAGE in h.get("lifecycleStages", [])]
    need(len(pauses) == 1 and pauses[0].get("timeoutConfiguration", {}).get("action") == "ROLLBACK",
         "Required private traffic PAUSE with rollback-on-timeout is not configured")
    lb, = w["loadBalancers"]
    advanced = lb["advancedConfiguration"]
    public_rule, test_rule = advanced["productionListenerRule"], advanced["testListenerRule"]
    old_group = gate.rule_group(alb, public_rule)
    green_group, = {lb["targetGroupArn"], advanced["alternateTargetGroupArn"]} - {old_group}
    port = lb["containerPort"]
    need(port == 8080, "Candidate smoke expects the private CMS ingress on port 8080")
    gate.targets(alb, old_group, port)
    original_hosts = {row["containerInstanceArn"] for row in tasks(WEB)}
    cluster_arn = w["clusterArn"]
    original_constraints = w.get("placementConstraints", [])
    need(original_constraints == [{"type": "distinctInstance"}], "Expected only the diagnosed service placement constraint")
    need(len({t.get("containerInstanceArn") for t in tasks(WEB)}) == 2, "Original web replicas are not distributed on the two hosts")
    baseline = {d["serviceDeploymentArn"] for d in services_deployments()}
    need(not any(d["status"] in {"PENDING","IN_PROGRESS","ROLLBACK_REQUESTED","ROLLBACK_IN_PROGRESS","STOP_REQUESTED"} for d in services_deployments()), "Another native web deployment is still in flight")
    base_w, base_j = taskdef(w["taskDefinition"]), taskdef(j["taskDefinition"])
    total_cpu = sum(c.get("cpu", 0) for c in base_w["containerDefinitions"])
    total_mem = sum(c.get("memoryReservation") or c.get("memory", 0) for c in base_w["containerDefinitions"])
    need(base_w["networkMode"] == "awsvpc" and base_j["networkMode"] == "awsvpc", "Staging task networking changed")
    before = resource_headroom()
    need(sorted(free for free, _, _ in before) == [0, 1], "Network-capacity shape changed; no pause attempted")
    public_smoke()
    new_w = prepare(base_w, ("backend",))
    new_j = prepare(base_j, ("celery-worker", "celery-beat"))
    ecs.tag_resource(resourceArn=j["serviceArn"], tags=[{"key": TAG, "value": MARKER}])
    started_web = False
    web_done = False
    jobs_done = False
    placement_relaxed = False
    deployment_arn = None
    try:
        need(marker(service(JOBS)) == MARKER and service(JOBS)["desiredCount"] == 1, "Pause not safely owned")
        ecs.update_service(cluster=CLUSTER, service=JOBS, desiredCount=0)
        print("Approved staging worker and Beat pause started; original two web targets still serve.", flush=True)
        wait(lambda: service(JOBS)["runningCount"] == 0 and
             all(free == 1 and cpu >= total_cpu and mem >= total_mem for free, cpu, mem in resource_headroom()),
             150, "No placement capacity after approved pause")
        need(healthy(WEB, 2, WEB_BASE), "Old web replicas are not both healthy before rollout")
        started_web = True
        placement_relaxed = True
        ecs.update_service(cluster=CLUSTER, service=WEB, taskDefinition=new_w, placementConstraints=[])
        print(f"Started native blue-green staging rollout to {new_w.rsplit('/', 1)[-1]}.", flush=True)
        def test_gate():
            nonlocal deployment_arn
            new_arn = gate.select(services_deployments(), baseline)
            if not new_arn:
                return False
            need(deployment_arn is None or deployment_arn == new_arn, "Deployment identity changed")
            deployment_arn = new_arn
            return gate.decide(ecs, alb, arn=new_arn, service_arn=w["serviceArn"], cluster_arn=cluster_arn,
                               task_definition=new_w, image=IMAGE, digest=DIGEST, read_tasks=lambda: tasks(WEB),
                               original_hosts=original_hosts, public_rule=public_rule, test_rule=test_rule,
                               old_group=old_group, green_group=green_group, port=port, smoke=smoke_candidates)

        wait(test_gate, 440, "Native private test-traffic gate did not open; do not continue")
        print("PASS: candidate-only private GET smoke passed and the one native PAUSE was continued.", flush=True)

        def web_ready():
            state = gate.deployment(ecs, deployment_arn)
            if state["status"] in gate.TERMINAL:
                raise RuntimeError("Native staging deployment ended without promoting the candidate")
            return (state["status"] == "SUCCESSFUL" and gate.rule_group(alb, public_rule) == green_group
                    and healthy(WEB,2,new_w,("backend",)))
        wait(web_ready, 780, "Timed out waiting for already-validated native blue-green deployment to finish")
        need(len({t.get("containerInstanceArn") for t in tasks(WEB)}) == 2, "Candidate replicas did not land one per host")
        public_smoke()
        ecs.update_service(cluster=CLUSTER, service=WEB, placementConstraints=original_constraints)
        need(service(WEB).get("placementConstraints") == original_constraints, "Original placement protection not verified")
        placement_relaxed = False
        web_done = True
        print("PASS: both active staging backend replicas use the exact sealed digest; public readiness passed.", flush=True)
        restore_jobs(new_j)
        wait(lambda: healthy(JOBS,1,new_j,("celery-worker","celery-beat")),225,"New staging jobs did not become healthy")
        jobs_done = True
        public_smoke()
        ecs.untag_resource(resourceArn=j["serviceArn"],tagKeys=[TAG])
        print("PASS: staging worker and scheduler are healthy on the same digest; no production resources changed.", flush=True)
    finally:
        if not jobs_done:
            if started_web and not web_done:
                try:
                    abandon_web(deployment_arn, new_w, w["serviceArn"], cluster_arn)
                    wait(lambda: healthy(WEB,2,WEB_BASE),480,"Original two web replicas not yet stable after rollback")
                except Exception as exc:
                    print("Rollback request requires readback:", type(exc).__name__, flush=True)
            if placement_relaxed:
                try:
                    ecs.update_service(cluster=CLUSTER, service=WEB, placementConstraints=original_constraints)
                    need(service(WEB).get("placementConstraints")==original_constraints, "Original placement protection restore not confirmed")
                    print("PASS: original staging web placement protection restored.", flush=True)
                except Exception as exc:
                    print("Placement protection requires immediate readback:", type(exc).__name__, flush=True)
            restore_jobs(j["taskDefinition"])
            wait(lambda: healthy(JOBS,1,j["taskDefinition"]),420,"Original worker/scheduler restore needs immediate attention")
            ecs.untag_resource(resourceArn=j["serviceArn"],tagKeys=[TAG])
            print("PASS: original worker and scheduler recovered after staging rollout did not fully pass.", flush=True)


def rescue():
    j = service(JOBS)
    if marker(j) != MARKER:
        print("No outstanding worker pause for this run.",flush=True)
        return
    w=service(WEB)
    if not w.get("placementConstraints"):
        ecs.update_service(cluster=CLUSTER, service=WEB, placementConstraints=[{"type":"distinctInstance"}])
        need(service(WEB).get("placementConstraints")==[{"type":"distinctInstance"}], "Could not restore placement protection")
    restore_jobs(JOBS_BASE)
    wait(lambda: healthy(JOBS,1,JOBS_BASE),420,"Original staging worker/scheduler still not healthy")
    ecs.untag_resource(resourceArn=j["serviceArn"],tagKeys=[TAG])
    print("PASS: original staging worker and scheduler recovered.",flush=True)


if sys.argv[1:] == ["deploy"]:
    deploy()
elif sys.argv[1:] == ["restore-owned-pause"]:
    rescue()
else:
    raise SystemExit("Unknown or missing staging action")
