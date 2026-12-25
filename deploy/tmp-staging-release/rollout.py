"""Replace only the backend and frontend on existing Stockholm staging capacity."""
import base64
import concurrent.futures
import os
import re
import signal
import time
import urllib.error
import urllib.request
from pathlib import Path

import boto3
from botocore.exceptions import ClientError

REGION = "eu-north-1"
ACCOUNT = "110156539003"
CLUSTER = "amaris-ecs-staging"
SERVICE = "amaris-web-staging-stateless"
ECR = "amaris-staging-frontend"
REGISTRY = f"{ACCOUNT}.dkr.ecr.{REGION}.amazonaws.com"
OLD_REVISION = "amaris-staging-admin-native-monitoring-full-candidate:55"
DIGESTS = {
    "backend": "sha256:a52538b6dd466e69250d1696c4b20a21c7028b81db38a2d926b04e25df236c91",
    "frontend": "sha256:cd3be22a73239947d3f11a9f431ac67c2e85e292195d44bca328d4e383b43262",
    "cms": "sha256:8eb04fe3b385090e9aa02961f77398ad09b6bf33ab07f6669a5bb7acce22c0d3",
    "voice": "sha256:ae516ac0fcb70d82e4a050b7ed7de9eec775e8329852e32c25bfc7b4e4fa6d19",
}
NEW_DIGESTS = {"backend": os.environ["NEW_BACKEND"], "frontend": os.environ["NEW_FRONTEND"]}
SITE = "https://16.171.164.5"
VOICE_URL = "http://127.0.0.1:8090"
# The hard limits stay. Real use is about 3% of them, so reserve less to fit beside the current copies.
RESERVE = {"backend": 1024, "frontend": 768}
ORIGINS = ("https://51.20.206.175", "https://16.171.164.5")
BAD = {"FAILED", "STOPPED", "ROLLBACK_REQUESTED", "ROLLBACK_IN_PROGRESS", "ROLLBACK_SUCCESSFUL", "ROLLBACK_FAILED"}


def check(condition, message):
    if not condition:
        raise RuntimeError(message)


def wait(label, limit, condition):
    end = time.monotonic() + limit
    while time.monotonic() < end:
        value = condition()
        if value:
            return value
        time.sleep(5)
    raise TimeoutError(label)


def main():
    def aws(service):
        return boto3.client(service, region_name=REGION)

    check(aws("sts").get_caller_identity()["Account"] == ACCOUNT, "Staging account guard")
    ecs, alb, ssm, ecr = (aws(name) for name in ("ecs", "elbv2", "ssm", "ecr"))
    check("ContinueServiceDeployment" in ecs.meta.service_model.operation_names, "Native rollback API missing")

    def service():
        row, = ecs.describe_services(cluster=CLUSTER, services=[SERVICE])["services"]
        return row

    def tasks():
        arns = ecs.list_tasks(cluster=CLUSTER, serviceName=SERVICE, desiredStatus="RUNNING")["taskArns"]
        return ecs.describe_tasks(cluster=CLUSTER, tasks=arns)["tasks"] if arns else []

    def ip(task):
        row, = [v["value"] for obj in task["attachments"] for v in obj["details"]
                if v["name"] == "privateIPv4Address" and obj["type"] == "ElasticNetworkInterface"]
        return row

    def healthy(group):
        return {x["Target"]["Id"] for x in alb.describe_target_health(TargetGroupArn=group)["TargetHealthDescriptions"]
                if x["TargetHealth"]["State"] == "healthy" and x["Target"]["Port"] == 8080}

    def route(rule):
        row, = alb.describe_rules(RuleArns=[rule])["Rules"]
        action, = [a for a in row["Actions"] if a["Type"] == "forward"]
        if "ForwardConfig" not in action:
            return action["TargetGroupArn"]
        group, = [x["TargetGroupArn"] for x in action["ForwardConfig"]["TargetGroups"] if x.get("Weight", 1) > 0]
        return group

    def stable(revision):
        s, replicas = service(), tasks()
        return (s["taskDefinition"] == revision and (s["desiredCount"], s["runningCount"], s["pendingCount"]) == (2, 2, 0)
                and len(s["deployments"]) == 1 and len(replicas) == 2
                and all(x["taskDefinitionArn"] == revision and x.get("healthStatus") == "HEALTHY" for x in replicas))

    def history():
        return ecs.list_service_deployments(cluster=CLUSTER, service=SERVICE, maxResults=10)["serviceDeployments"]

    def status(origin, path="/health/live/"):
        class NoRedirect(urllib.request.HTTPRedirectHandler):
            def redirect_request(self, *args):
                return None
        try:
            with urllib.request.build_opener(NoRedirect).open(origin + path, timeout=5) as reply:
                return reply.status
        except urllib.error.HTTPError as err:
            return err.code
        except OSError:
            return 0

    s = service()
    old = s["taskDefinition"]
    check(old.rsplit("/", 1)[-1] == OLD_REVISION and stable(old), "The two expected originals must be healthy")
    check(history()[0]["status"] in {"SUCCESSFUL", "ROLLBACK_SUCCESSFUL"}, "Concurrent ECS deployment detected")
    check(s["deploymentController"]["type"] == "ECS", "Not the native staging deployment controller")
    cfg = s["deploymentConfiguration"]
    check(cfg["strategy"] == "BLUE_GREEN" and cfg["minimumHealthyPercent"] == 100
          and cfg["maximumPercent"] == 200 and 1 <= cfg["bakeTimeInMinutes"] <= 10,
          "Required blue-green safety settings are missing")
    check(any(h["targetType"] == "PAUSE" and "POST_TEST_TRAFFIC_SHIFT" in h["lifecycleStages"]
              and h.get("timeoutConfiguration", {}).get("action") == "ROLLBACK" for h in cfg["lifecycleHooks"]),
          "Required pre-traffic rollback pause is missing")
    check([c["type"] for c in s["placementConstraints"]] == [], "Unexpected placement rule")
    lb, = s["loadBalancers"]
    check(lb["containerName"] == "cms" and lb["containerPort"] == 8080, "Unexpected load balancer settings")
    rules = lb["advancedConfiguration"]
    public, test = rules["productionListenerRule"], rules["testListenerRule"]
    old_group = route(public)
    new_group, = {lb["targetGroupArn"], rules["alternateTargetGroupArn"]} - {old_group}
    check(public != test and healthy(old_group) == {ip(x) for x in tasks()}, "Original targets do not match")
    td = ecs.describe_task_definition(taskDefinition=old, include=["TAGS"])
    spec = td["taskDefinition"]
    check(spec["runtimePlatform"]["cpuArchitecture"] == "ARM64" and spec["networkMode"] == "awsvpc", "Unexpected task architecture")
    for component, digest in DIGESTS.items():
        original, = [row["image"] for row in spec["containerDefinitions"] if row["name"] == component]
        check(original.endswith("@" + digest), "Original image changed: " + component)
        if component != "cms":
            check(original == f"{REGISTRY}/{ECR}@{digest}", "Unexpected image repository")
            check(ecr.batch_get_image(repositoryName=ECR, imageIds=[{"imageDigest": digest}])["images"],
                  "Rollback manifest missing: " + component)
    need_mem = sum(RESERVE.get(x["name"], x.get("memoryReservation", x.get("memory", 0))) for x in spec["containerDefinitions"])
    print("CONTAINERS", [(x["name"], x["essential"], x.get("cpu"), x.get("memory"), [p.get("containerPort") for p in x.get("portMappings", [])]) for x in spec["containerDefinitions"]], "task", spec.get("cpu"), spec.get("memory"), flush=True)
    need_cpu = sum(x.get("cpu", 0) for x in spec["containerDefinitions"])
    host_arns = ecs.list_container_instances(cluster=CLUSTER, status="ACTIVE")["containerInstanceArns"]
    host_rows = ecs.describe_container_instances(cluster=CLUSTER, containerInstances=host_arns)["containerInstances"]
    eligible, slots, used = {}, 0, {}
    everything = [a for page in ecs.get_paginator("list_tasks").paginate(cluster=CLUSTER) for a in page["taskArns"]]
    for task in ecs.describe_tasks(cluster=CLUSTER, tasks=everything)["tasks"]:
        if any(a["type"] == "ElasticNetworkInterface" for a in task["attachments"]):
            used[task["containerInstanceArn"]] = used.get(task["containerInstanceArn"], 0) + 1
    for host in host_rows:
        attrs = {a["name"]: a.get("value") for a in host.get("attributes", [])}
        free = {r["name"]: r.get("integerValue", 0) for r in host["remainingResources"]}
        arn = host["containerInstanceArn"]
        if (host["status"] == "ACTIVE" and host["agentConnected"]
            and attrs.get("ecs.cpu-architecture") == "arm64"
            and free.get("MEMORY", 0) >= need_mem and free.get("CPU", 0) >= need_cpu):
            eligible[arn] = host["ec2InstanceId"]
            # Each awsvpc task needs its own network interface: three on t4g.xlarge, two on *.large.
            limit = 3 if attrs.get("ecs.instance-type", "").endswith("xlarge") else 2
            slots += max(0, min(limit - used.get(arn, 0) - host["pendingTasksCount"], free["MEMORY"] // need_mem))
            print("ROOM", attrs.get("ecs.instance-type"), "interfaces used", used.get(arn, 0), "starting", host["pendingTasksCount"], "free MB", free["MEMORY"], flush=True)
    check(slots >= 2, "No room for two more website copies on the running servers")
    origin = next((x for x in ORIGINS if status(x) == 200 and status(x, "/login") == 200), None)
    check(origin, "No trusted staging HTTPS origin was available")
    check(stable(old), "Staging changed during preflight")
    before = {x["serviceDeploymentArn"] for x in history()}
    in_fields = ecs.meta.service_model.operation_model("RegisterTaskDefinition").input_shape.members
    payload = {k: value for k, value in spec.items() if k in in_fields}
    if td.get("tags"):
        payload["tags"] = [x for x in td["tags"] if not x["key"].startswith("aws:")]
    backend, = [x for x in payload["containerDefinitions"] if x["name"] == "backend"]
    check("amaris_web_staging" in backend["entryPoint"][2] and "AMARIS_RDS_RUNTIME_URL" in {x["name"] for x in backend["secrets"]},
          "The website is not on the RDS database")
    check({"AMARIS_TUTOR_LIBRARY_AWS_WRITES", "AMARIS_TUTOR_LIBRARY_S3_BUCKET"} <= {x["name"] for x in backend["environment"]},
          "The Library settings are missing")
    check({"name": "AMARIS_ASSISTANT_VOICE_URL", "value": VOICE_URL} in backend["environment"], "George's setting is missing")
    check("export AI_ENQUIRY_AUTOREPLY_ENABLED=true" in backend["entryPoint"][2], "Enquiry replies are not switched on")
    check({"name": "PUBLIC_SITE_URL", "value": SITE} in backend["environment"], "The website address is missing")
    names = {x["name"] for x in backend["environment"] + backend["secrets"]}
    check({"name": "AMARIS_DIRECT_UPLOADS_ENABLED", "value": "true"} in backend["environment"], "The large upload setting is missing")
    check({"AMARIS_LIVE_CLASS_RECORDING_S3_BUCKET", "AMARIS_LIVE_CLASS_RECORDING_ENABLED", "ACADEMY_MEDIA_BUCKET"} <= names,
          "The class recording or lesson video settings are missing")
    for component, digest in NEW_DIGESTS.items():
        check(re.fullmatch(r"sha256:[0-9a-f]{64}", digest) and digest != DIGESTS.get(component), "Bad new image: " + component)
        image = ecr.batch_get_image(repositoryName=ECR, imageIds=[{"imageDigest": digest}])["images"][0]
        # Keep the image: the registry's clean-up rule never removes inuse-* tags.
        ecr.put_image(repositoryName=ECR, imageManifest=image["imageManifest"], imageManifestMediaType=image["imageManifestMediaType"],
                      imageTag=f"inuse-web-{component}-{os.environ['GITHUB_RUN_ID']}-{os.environ['GITHUB_RUN_ATTEMPT']}")
        box, = [x for x in payload["containerDefinitions"] if x["name"] == component]
        box["image"] = f"{REGISTRY}/{ECR}@{digest}"
    candidate = ecs.register_task_definition(**payload)["taskDefinition"]["taskDefinitionArn"]
    probe = base64.b64encode(Path(__file__).with_name("probe.py").read_bytes()).decode("ascii")
    print("STAGING_STUDENT_TUTOR_RELEASE_PREFLIGHT_OK", "hosts", len(eligible), "pause minutes",
          [h.get("timeoutConfiguration", {}).get("timeoutInMinutes") for h in cfg["lifecycleHooks"]], "bake", cfg["bakeTimeInMinutes"], flush=True)

    def owned():
        updates = [x for x in history() if x["serviceDeploymentArn"] not in before]
        if not updates:
            return None
        check(len(updates) == 1, "Another staging deployment intervened")
        state, = ecs.describe_service_deployments(
            serviceDeploymentArns=[updates[0]["serviceDeploymentArn"]]
        )["serviceDeployments"]
        deployed, = ecs.describe_service_revisions(
            serviceRevisionArns=[state["targetServiceRevision"]["arn"]]
        )["serviceRevisions"]
        check(state["serviceArn"] == s["serviceArn"] and deployed["taskDefinition"] == candidate, "Not our deployment")
        return state

    def private_probe(task, migrate=False):
        host = eligible[task["containerInstanceArn"]]
        c, = [x for x in task["containers"] if x["name"] == "backend"]
        check(all(any(x["name"] == component and x.get("imageDigest") == digest
                      for x in task["containers"]) for component, digest in {**DIGESTS, **NEW_DIGESTS}.items()),
              "Candidate digests differ from the verified release")
        check(c.get("imageDigest") == NEW_DIGESTS["backend"] and re.fullmatch(r"[a-f0-9]{64}", c["runtimeId"]),
              "Candidate container identity proof failed")
        voice, = [x for x in task["containers"] if x["name"] == "voice"]
        check(voice["lastStatus"] == "RUNNING" and re.fullmatch(r"[a-f0-9]{64}", voice["runtimeId"]), "George is not running")
        mode = "--migrate" if migrate else "--inspect"
        marker = "STAGING_STUDENT_TUTOR_COMPATIBLE_SCHEMA_OK" if migrate else "STAGING_STUDENT_TUTOR_PRIVATE_GATE_OK"
        cmd = f"printf '%s' {probe} | base64 -d | timeout --kill-after=2 {150 if migrate else 60} docker exec -i {c['runtimeId']} python - {mode}"
        command = ssm.send_command(
            InstanceIds=[host], DocumentName="AWS-RunShellScript", TimeoutSeconds=60,
            Parameters={"commands": [cmd] if migrate else [cmd + " || exit 1", f"echo VOICE_USE $(docker stats --no-stream --format '{{{{.MemUsage}}}}' {voice['runtimeId']} | cut -d/ -f1)"], "executionTimeout": ["165" if migrate else "75"]},
            Comment="Verify isolated Stockholm stage candidate and state-only migration",
        )["Command"]["CommandId"]

        def read():
            try:
                report = ssm.get_command_invocation(CommandId=command, InstanceId=host)
            except ClientError as err:
                if err.response["Error"]["Code"] == "InvocationDoesNotExist":
                    return False
                raise
            if report["Status"] in ("Pending", "InProgress", "Delayed"):
                return False
            if report["Status"] != "Success" or marker not in report["StandardOutputContent"]:
                reason = re.search(r"STAGING_STUDENT_TUTOR_PRIVATE_GATE_FAILED ([A-Za-z]+)\b(?: line [0-9 ]+)?", report.get("StandardOutputContent", ""))
                print("STAGING_STUDENT_TUTOR_PROBE_FAILURE", mode, report["Status"],
                      reason.group(0).split("FAILED ")[1] if reason else "unclassified", flush=True)
            for line in re.findall(r"^(?:DIRECT_UPLOAD_OK|PAYFAST_OK|ADMIN_DESIGN_OK|MONITORING_READS_OK|LIVE_ACTIVITY_OK|LIVE_STUDENTS_OK|PARENT_REPORTS_OK|REFUNDS_OK|NUMBERS_OK [0-9]+ students [0-9]+ tutors|STANDARD_SHARE_OK|OLD_PAYMENTS_TO_REPORT [0-9]+|CLASS_RECORDING_OK|LESSON_VIDEO_OK|VOICE_SPEED [0-9.]+ seconds to make [0-9.]+ seconds|VOICE_USE [0-9.]+[KMG]iB)", report["StandardOutputContent"], re.M):
                print(line, flush=True)
            check(report["Status"] == "Success" and marker in report["StandardOutputContent"],
                  "Private admin or worker checks failed")
            return True

        wait("Private admin release checks timed out", 200 if migrate else 105, read)

    def test_gate():
        state = owned()
        if not state:
            return False
        check(state["status"] not in BAD, "Candidate entered failure or rollback")
        hooks = [h for h in state.get("lifecycleHookDetails", [])
                 if h["targetType"] == "PAUSE" and h["status"] == "AWAITING_ACTION"]
        check(state["status"] != "SUCCESSFUL", "ECS reported completion without the private release gate")
        if state.get("lifecycleStage") != "POST_TEST_TRAFFIC_SHIFT" or not hooks:
            return False
        hook, = hooks
        check(hook["timeoutAction"] == "ROLLBACK" and hook["expiresAt"].timestamp() - time.time() > 330,
              "Too little time remains for safe private checks")
        replicas = tasks()
        old_tasks = [x for x in replicas if x["taskDefinitionArn"] == old]
        new_tasks = [x for x in replicas if x["taskDefinitionArn"] == candidate]
        check(len(old_tasks) == len(new_tasks) == 2, "Both revisions must have two healthy replicas")
        check(all(x.get("healthStatus") == "HEALTHY" for x in old_tasks + new_tasks), "Unhealthy ECS task at test gate")
        hosts = {x["containerInstanceArn"] for x in new_tasks}
        check(hosts and hosts.issubset(eligible), "Candidate tasks used unexpected hosts")
        check(route(public) == old_group and route(test) == new_group
              and healthy(old_group) == {ip(x) for x in old_tasks} and healthy(new_group) == {ip(x) for x in new_tasks},
              "Pre-traffic ALB targets do not match candidate and rollback tasks")
        private_probe(new_tasks[0], migrate=True)
        print("STAGING_STUDENT_TUTOR_COMPATIBLE_SCHEMA_OK", flush=True)
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            list(pool.map(private_probe, new_tasks))
        new_state = owned()
        h, = [row for row in new_state["lifecycleHookDetails"] if row["hookId"] == hook["hookId"]]
        check(new_state.get("lifecycleStage") == "POST_TEST_TRAFFIC_SHIFT" and h["status"] == "AWAITING_ACTION"
              and h["expiresAt"].timestamp() > time.time() and route(public) == old_group,
              "Traffic or the test gate changed during verification")
        ecs.continue_service_deployment(
            serviceDeploymentArn=state["serviceDeploymentArn"], hookId=hook["hookId"], action="CONTINUE"
        )
        print("STAGING_STUDENT_TUTOR_PRIVATE_OK replicas=2", flush=True)
        return True

    def baked():
        state = owned()
        check(state and state["status"] not in BAD, "Staging deployment failed during bake")
        if state["status"] == "SUCCESSFUL" or state.get("lifecycleStage") == "BAKE_TIME":
            check(route(public) == new_group and status(origin) == 200 and status(origin, "/login") == 200
                  and status(origin, "/admin/automated-tasks/") == 302, "Public HTTPS or admin access guard failed")
            check(status(origin, "/motion.js") == 200 and status(origin, "/fonts/red-hat-display.woff2") == 200, "The new design files are missing")
            check(status(origin, "/student-presence.js") == 200 and status(origin, "/admin/monitoring/live-activity/") == 302, "The student page script failed")
            print("PAST_PAPERS signed out", status(origin, "/dashboard/exam-papers"), flush=True)
            check(status(origin, "/dashboard") in {200, 302, 303, 307, 308}, "Student dashboard bridge failed")
            check(status(origin, "/ai-guide") == 200 and status(origin, "/ai-guide/welcome.mp3") == 200, "The AI Guide failed")
        return state["status"] == "SUCCESSFUL" and stable(candidate)

    def interrupt(*_):
        raise RuntimeError("Staging release interrupted")

    signal.signal(signal.SIGINT, interrupt)
    signal.signal(signal.SIGTERM, interrupt)
    try:
        check(stable(old) and route(public) == old_group and len(history()) > 0
              and history()[0]["serviceDeploymentArn"] in before, "Staging changed before update")
        ecs.update_service(cluster=CLUSTER, service=SERVICE, taskDefinition=candidate)
        wait("Native candidate gate timed out", 720, test_gate)
        wait("Native staging bake timed out", cfg["bakeTimeInMinutes"] * 60 + 300, baked)
        print("STAGING_STUDENT_TUTOR_DEPLOYED", candidate.rsplit("/", 1)[-1], "replicas=2", flush=True)
    except BaseException:
        state = owned()
        if state and state["status"] in {"PENDING", "IN_PROGRESS"}:
            ecs.stop_service_deployment(serviceDeploymentArn=state["serviceDeploymentArn"], stopType="ROLLBACK")
        if state and state["status"] != "SUCCESSFUL":
            wait("Original staging replicas did not recover", 660, lambda: stable(old) and route(public) == old_group)
            print("STAGING_STUDENT_TUTOR_ROLLED_BACK replicas=2", flush=True)
        raise


if __name__ == "__main__":
    main()
