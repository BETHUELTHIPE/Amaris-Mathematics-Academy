"""Roll the one approved sealed backend to staging, preserving rollback and the singleton worker."""
import copy
import os
import sys
import time
import urllib.request

import boto3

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


def abandon_web(baseline):
    ongoing = [d for d in services_deployments() if d["serviceDeploymentArn"] not in baseline]
    active = {"PENDING", "IN_PROGRESS", "STOP_REQUESTED", "ROLLBACK_REQUESTED", "ROLLBACK_IN_PROGRESS"}
    item = next((d for d in ongoing if d["status"] in active), None)
    if item and item["status"] in ("PENDING", "IN_PROGRESS"):
        ecs.stop_service_deployment(serviceDeploymentArn=item["serviceDeploymentArn"], stopType="ROLLBACK")
        print("Requested native staging rollback without altering alarm configuration.", flush=True)
    elif not item and any(d["status"] == "SUCCESSFUL" for d in ongoing):
        if not healthy(WEB, 2, WEB_BASE):
            ecs.update_service(cluster=CLUSTER, service=WEB, taskDefinition=WEB_BASE)
            print("Requested an exact baseline blue-green return after the new web failed public smoke.", flush=True)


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
        def web_ready():
            added = [x for x in services_deployments() if x["serviceDeploymentArn"] not in baseline]
            if added and added[0]["status"] in {"FAILED","STOPPED","ROLLBACK_FAILED","ROLLBACK_SUCCESSFUL"}:
                raise RuntimeError("Native staging deployment ended without promoting the candidate")
            return bool(added and added[0]["status"] == "SUCCESSFUL" and healthy(WEB,2,new_w,("backend",)))
        wait(web_ready, 780, "Timed out waiting for native blue-green deployment to finish")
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
                    abandon_web(baseline)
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
