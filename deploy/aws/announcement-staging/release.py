"""Roll only the approved Django Announcements backend to the existing staging ECS service."""
import copy
import hashlib
import json
import secrets
import os
from pathlib import Path
import re
import ssl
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
WEB_BASE = "amaris-ecs-staging-alb-web:44"
JOBS_BASE = "amaris-ecs-staging-singleton-jobs:15"
REPO = "amaris-staging-frontend"
REV = "1da63833bdefdee2a43fe77bb0397da36da7d947"
DIGEST = "sha256:6e78dbaac62ab9ef86cf62a0a9fe41ddcb67bb7063180c9d1247c6a66783e58c"
IMAGE_ID = os.environ["STAGING_FRONTEND_CONFIG"]
BACK_REV = "fee51ad746b995ff8a52e71a88ef8858108e175c"
BACK_DIGEST = "sha256:734656cf08b0c1c6a08933c4fce68333570113583f9c2972587a1edd35d74903"
BACK_IMAGE_ID = os.environ["STAGING_ANNOUNCEMENT_BACK_CONFIG"]
if not all(re.fullmatch(r"sha256:[a-f0-9]{64}", value) for value in (DIGEST, IMAGE_ID, BACK_DIGEST, BACK_IMAGE_ID)):
    raise RuntimeError("Unverified staging image coordinates")
BASE_DIGESTS = {
    "frontend": "sha256:6e78dbaac62ab9ef86cf62a0a9fe41ddcb67bb7063180c9d1247c6a66783e58c",
    "backend": "sha256:1e0784e76c3414081278edb11b15a769a41f10851846ac626326eecf211640a1",
    "cms": "sha256:8eb04fe3b385090e9aa02961f77398ad09b6bf33ab07f6669a5bb7acce22c0d3",
}
IMAGE = f"{ACCOUNT}.dkr.ecr.{REGION}.amazonaws.com/{REPO}@{DIGEST}"
BACK_IMAGE = f"{ACCOUNT}.dkr.ecr.{REGION}.amazonaws.com/{REPO}@{BACK_DIGEST}"
ORIGIN = "https://16.171.164.5"
TAG = "AmarisApprovedAnnouncementStagingPause"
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


def frontend_task_definition(task, keep):
    need(task["taskRoleArn"] == f"arn:aws:iam::{ACCOUNT}:role/amaris-staging-course-media-MediaTaskRole-H5dYl9GFCupC", "Unexpected staging website task role")
    new = {key: copy.deepcopy(value) for key, value in task.items() if key in keep and key != "tags"}
    containers = new["containerDefinitions"]
    need(set(BASE_DIGESTS) == {c["name"] for c in containers} and len(containers) == len(BASE_DIGESTS),
         "Unexpected set of staging web containers")
    for c in containers:
        name = c["name"]
        if name == "frontend":
            c["image"] = IMAGE
        elif name == "backend":
            c["image"] = BACK_IMAGE
            env = {item["name"]: item["value"] for item in c.get("environment", [])}
            need("AMARIS_ANNOUNCEMENT_AWS_STORAGE_ENABLED" not in env, "Unexpected pre-existing announcement flag")
            need(env.get("ACADEMY_MEDIA_BUCKET") == "amaris-mathematics-academy-media-stage-110156539003-eu-north-1", "Unexpected staging bucket")
            env.update(AMARIS_ANNOUNCEMENT_AWS_STORAGE_ENABLED="true", RELEASE_GIT_SHA=BACK_REV)
            c["environment"] = [{"name": k, "value": v} for k, v in env.items()]
        else:
            # Reuse the running backend and CMS exactly, even if the old task definition
            # expressed their image using a tag rather than a digest.
            original = c["image"]
            repository, marker, existing_digest = original.partition("@")
            if marker:
                need(existing_digest == BASE_DIGESTS[name], "Existing component digest changed")
            if ":" in repository.rsplit("/", 1)[-1]:
                repository = repository.rsplit(":", 1)[0]
            need(re.fullmatch(r"[a-zA-Z0-9._/-]+(?::[0-9]+/[a-z0-9._/-]+)?", repository),
                 "Unexpected existing backend/sidecar image repository syntax")
            c["image"] = f"{repository}@{BASE_DIGESTS[name]}"
    return new


def exact_web_digests(frontend_digest, backend_digest=BASE_DIGESTS["backend"]):
    expected = {**BASE_DIGESTS, "frontend": frontend_digest, "backend": backend_digest}
    rows = tasks(WEB)
    return len(rows) == 2 and all(
        {c["name"]: c.get("imageDigest") for c in row["containers"]} == expected for row in rows
    )


class RejectRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def public_smoke(candidate=False):
    # The existing staging IP has no independently trusted public hostname/cert
    # in current CI. Use anonymous GETs only, and prove image identity privately.
    from urllib.error import HTTPError
    client = urllib.request.build_opener(RejectRedirect(), urllib.request.HTTPSHandler(
        context=ssl._create_unverified_context()))
    for suffix in ("/health/live/", "/health/ready/", "/api/v1/settings/", "/api/v1/announcements/", "/announcements", "/login"):
        with client.open(ORIGIN + suffix, timeout=12) as page:
            need(page.status == 200, "Unexpected public staging smoke result for " + suffix)
    for suffix in (("/dashboard", "/dashboard/account") if candidate else ("/dashboard",)):
        try:
            with client.open(ORIGIN + suffix, timeout=12) as page:
                body = page.read(512 * 1024).decode(errors="replace")
                need("/login?next=" in body and "Cell phone number" not in body,
                     "Anonymous dashboard did not present a safe login redirect")
        except HTTPError as exc:
            need(exc.code in (302, 303, 307, 308) and
                 exc.headers.get("Location", "").removeprefix(ORIGIN).startswith("/login?next="),
                 "Unexpected anonymous dashboard redirect")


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
    need(seconds >= 70, "Insufficient time for verified staging upload and cleanup")
    refs = [r["containerInstanceArn"] for r in rows]
    hosts = ecs.describe_container_instances(cluster=CLUSTER, containerInstances=refs)
    need(not hosts.get("failures") and len(hosts["containerInstances"]) == 2, "Cannot resolve both original ECS hosts")
    resolved = {h["containerInstanceArn"]: h["ec2InstanceId"] for h in hosts["containerInstances"]}
    code = Path(__file__).resolve().parents[3].joinpath("ops/qa/staging_announcement_editor_upload.py").read_text()
    storage = boto3.client("s3", region_name=REGION)
    bucket = "amaris-mathematics-academy-media-stage-110156539003-eu-north-1"
    need(not storage.get_bucket_policy_status(Bucket=bucket)["PolicyStatus"]["IsPublic"], "Staging bucket must be private")
    need(all(storage.get_public_access_block(Bucket=bucket)["PublicAccessBlockConfiguration"].values()), "S3 public block must remain enabled")
    need(storage.get_bucket_versioning(Bucket=bucket)["Status"] == "Enabled", "S3 test needs exact-version cleanup")
    token = secrets.token_hex(10)
    fixture = ("%PDF-1.4\n% Amaris synthetic upload " + token + "\n%%EOF\n").encode()
    digest = hashlib.sha256(fixture).hexdigest()
    expected = {**BASE_DIGESTS, "frontend": DIGEST, "backend": BACK_DIGEST}
    head, _ = rows
    for candidate in rows:
        need({c["name"]: c.get("imageDigest") for c in candidate["containers"]} == expected, "Unexpected green image")
    instance = resolved[head["containerInstanceArn"]]
    backend = next(c for c in head["containers"] if c["name"] == "backend")["runtimeId"].split("/")[-1]
    need(re.fullmatch(r"i-[a-f0-9]{17}", instance) and re.fullmatch(r"[a-f0-9]{64}", backend), "Unexpected green identity")
    args = ["timeout","--kill-after=3","57","docker","exec","-i",backend,"python","-c",code,token]
    reply = ssm.send_command(InstanceIds=[instance], DocumentName="AWS-RunShellScript",
        Comment="Amaris Announcements private disposable staging admin upload",
        TimeoutSeconds=65,Parameters={"commands":[shlex.join(args)],"executionTimeout":["62"]})
    command=reply["Command"]["CommandId"]
    reply=None
    while time.monotonic() < end - 13:
        try:
            reply=ssm.get_command_invocation(CommandId=command,InstanceId=instance)
        except ClientError as error:
            if error.response["Error"]["Code"]=="InvocationDoesNotExist":
                time.sleep(1)
                continue
            raise
        if reply["Status"] not in {"Pending","InProgress","Delayed"}:
            break
        time.sleep(2)
    if not reply or reply["Status"] in {"Pending","InProgress","Delayed"}:
        ssm.cancel_command(CommandId=command,InstanceIds=[instance])
        raise RuntimeError("Private test upload did not finish; native hook must roll back")
    lines=reply.get("StandardOutputContent","").splitlines()
    versions=[json.loads(line.split(" ",1)[1]) for line in lines if line.startswith("ANNOUNCEMENT_UPLOAD_VERSION ")]
    for item in versions:
        key, version=item["key"],item["version"]
        need(re.fullmatch(r"marketing/announcements/aws-v1/[0-9a-f]{32}\.pdf",key) and version,"Unexpected private test object")
        actual=storage.get_object(Bucket=bucket,Key=key,VersionId=version)["Body"].read(len(fixture)+1)
        need(actual == fixture, "Do not delete a private file that is not the exact fixture")
        storage.delete_object(Bucket=bucket,Key=key,VersionId=version)
        rows=storage.list_object_versions(Bucket=bucket,Prefix=key).get("Versions",[])
        need(all(v["VersionId"]!=version for v in rows), "Exact staging test version still exists")
    need(reply["Status"]=="Success" and len(versions)==1
         and "PASS_STAGING_ANNOUNCEMENT_EDITOR_UPLOAD "+digest in lines
         and "PASS_STAGING_ANNOUNCEMENT_EDITOR_DB_CLEANUP" in lines,
         "Private staged CMS upload or cleanup did not pass")
    print("PASS: real staging CMS editor uploaded a private S3 fixture; exact bytes and cleanup verified.",flush=True)


def verify_artifact():
    need(boto3.client("sts", region_name=REGION).get_caller_identity()["Account"] == ACCOUNT, "Wrong AWS account")
    for old in (BASE_DIGESTS["backend"], "sha256:8a02f416195ae50d96380deb61ce96ea048b71cf08a7fc305baa32147ecdf4a6"):
        rows=ecr.batch_get_image(registryId=ACCOUNT,repositoryName=REPO,imageIds=[{"imageDigest":old}])["images"]
        need(len(rows)==1 and rows[0]["imageId"]["imageDigest"]==old, "Original rollback or worker manifest missing; no pause")
    for digest, config in ((DIGEST, IMAGE_ID), (BACK_DIGEST, BACK_IMAGE_ID)):
        rows = ecr.batch_get_image(registryId=ACCOUNT, repositoryName=REPO, imageIds=[{"imageDigest": digest}])["images"]
        need(len(rows) == 1 and json.loads(rows[0]["imageManifest"])["config"]["digest"] == config,
             "ECR digest does not match the sealed package")


def deploy():
    verify_artifact()
    w, j = service(WEB), service(JOBS)
    need(revision(w) == WEB_BASE and revision(j) == JOBS_BASE, "Staging task baseline changed; no rollout started")
    need(healthy(WEB, 2, WEB_BASE) and exact_web_digests(BASE_DIGESTS["frontend"]) and healthy(JOBS, 1, JOBS_BASE), "Expected healthy 2 web + 1 job singleton")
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
    keep = ecs.meta.service_model.operation_model("RegisterTaskDefinition").input_shape.members
    new_w = ecs.register_task_definition(**frontend_task_definition(base_w, keep))["taskDefinition"]["taskDefinitionArn"]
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
        placement_relaxed = True
        ecs.update_service(cluster=CLUSTER, service=WEB, taskDefinition=new_w, placementConstraints=[])
        started_web = True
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
        print("PASS: candidate-only staged editor upload passed and the one native PAUSE was continued.", flush=True)

        def web_ready():
            state = gate.deployment(ecs, deployment_arn)
            if state["status"] in gate.TERMINAL:
                raise RuntimeError("Native staging deployment ended without promoting the candidate")
            return (state["status"] == "SUCCESSFUL" and gate.rule_group(alb, public_rule) == green_group
                    and healthy(WEB,2,new_w,("frontend",)) and exact_web_digests(DIGEST, BACK_DIGEST))
        wait(web_ready, 780, "Timed out waiting for already-validated native blue-green deployment to finish")
        need(len({t.get("containerInstanceArn") for t in tasks(WEB)}) == 2, "Candidate replicas did not land one per host")
        public_smoke(candidate=True)
        ecs.update_service(cluster=CLUSTER, service=WEB, placementConstraints=original_constraints)
        need(service(WEB).get("placementConstraints") == original_constraints, "Original placement protection not verified")
        placement_relaxed = False
        web_done = True
        print("PASS: both active staging frontend replicas use the exact sealed image pair; public readiness passed.", flush=True)
        restore_jobs(JOBS_BASE)
        wait(lambda: healthy(JOBS,1,JOBS_BASE),510,"Original staging jobs did not recover")
        jobs_done = True
        public_smoke(candidate=True)
        ecs.untag_resource(resourceArn=j["serviceArn"],tagKeys=[TAG])
        print("PASS: staging worker and scheduler are healthy on their unchanged task definition; no production resources changed.", flush=True)
    finally:
        if not jobs_done:
            if started_web and not web_done:
                try:
                    deployment_arn = deployment_arn or gate.select(services_deployments(), baseline)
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


if __name__ != "__main__":
    pass
elif sys.argv[1:] == ["deploy"]:
    deploy()
elif sys.argv[1:] == ["restore-owned-pause"]:
    rescue()
else:
    raise SystemExit("Unknown or missing staging action")