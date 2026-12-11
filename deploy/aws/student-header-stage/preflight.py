"""Guarded staging readback and disposable rollback image smoke. No service changes."""
import os
import time

import boto3

ACCOUNT = "110156539003"
CLUSTER = "amaris-ecs-staging"
WEB = "amaris-web-staging-stateless"
JOBS = "amaris-staging-singleton-jobs"
REGISTRY = f"{ACCOUNT}.dkr.ecr.eu-north-1.amazonaws.com/"
REPO = "amaris-staging-frontend"
BACK = "sha256:ce28a7b176e2858e2919ceed5690ccda30990236d0591d59d87348779994071c"
FRONT = "sha256:ad6660f4f12987e7350039ad426cd4fc6e8278ef73c9a97610301e8810864443"
WORKER = "sha256:8a02f416195ae50d96380deb61ce96ea048b71cf08a7fc305baa32147ecdf4a6"
ecs, ecr, alb, ec2 = (boto3.client(service) for service in ("ecs", "ecr", "elbv2", "ec2"))


def run():
    assert boto3.client("sts").get_caller_identity()["Account"] == ACCOUNT
    services = {s["serviceName"]: s for s in ecs.describe_services(cluster=CLUSTER, services=[WEB, JOBS])["services"]}
    w, j = (services[k] for k in (WEB, JOBS))
    for service, count, family in ((w, 2, "amaris-ecs-staging-alb-web:48"),
                                   (j, 1, "amaris-ecs-staging-singleton-jobs:15")):
        print("STAGING", service["serviceName"], service["taskDefinition"].rsplit("/", 1)[-1],
              [service[k] for k in ("desiredCount", "runningCount", "pendingCount")], flush=True)
        assert service["taskDefinition"].endswith("/" + family), "Changed stage baseline"
        assert service["status"] == "ACTIVE" and service["runningCount"] == service["desiredCount"] == count
        assert not service["pendingCount"]
    for name, count, expected in ((WEB, 2, {"backend": BACK, "frontend": FRONT}), (JOBS, 1, None)):
        ids = ecs.list_tasks(cluster=CLUSTER, serviceName=name, desiredStatus="RUNNING")["taskArns"]
        rows = ecs.describe_tasks(cluster=CLUSTER, tasks=ids)["tasks"]
        assert len(rows) == count
        for row in rows:
            observed = {container["name"]: container.get("imageDigest") for container in row["containers"]}
            if expected:
                assert all(observed.get(key) == digest for key, digest in expected.items())
            else:
                assert len(observed) == 2 and set(observed.values()) == {WORKER}
            print("STAGING_RUNNING_IMAGE_DIGESTS", name, observed, flush=True)
    td = ecs.describe_task_definition(taskDefinition=w["taskDefinition"])["taskDefinition"]
    c = next(c for c in td["containerDefinitions"] if c["name"] == "backend")
    env = {p["name"]: p["value"] for p in c.get("environment", [])}
    assert env["AMARIS_ANNOUNCEMENT_AWS_STORAGE_ENABLED"] == "true"
    assert env.get("ZOOM_TUTOR_PRESENCE_ENABLED", "").lower() != "true"
    print("BACKEND_ENTRYPOINT_MIGRATES", "migrate" in " ".join(c.get("command", []) + c.get("entryPoint", [])))
    dc = w["deploymentConfiguration"]
    assert dc["strategy"] == "BLUE_GREEN" and dc["alarms"]["enable"] and dc["alarms"]["rollback"]
    assert any(h["targetType"] == "PAUSE" and h.get("timeoutConfiguration", {}).get("action") == "ROLLBACK"
               for h in dc.get("lifecycleHooks", []))
    lb, = w["loadBalancers"]
    rule, = alb.describe_rules(RuleArns=[lb["advancedConfiguration"]["productionListenerRule"]])["Rules"]
    forward = next(a for a in rule["Actions"] if a["Type"] == "forward")
    live = [a["TargetGroupArn"] for a in forward.get("ForwardConfig", {}).get("TargetGroups", [])
            if a.get("Weight", 0) > 0] or [forward["TargetGroupArn"]]
    assert len(live) == 1
    state = [r["TargetHealth"]["State"] for r in alb.describe_target_health(TargetGroupArn=live[0])[
        "TargetHealthDescriptions"]]
    assert state == ["healthy", "healthy"], state
    hosts = ecs.list_container_instances(cluster=CLUSTER, status="ACTIVE")["containerInstanceArns"]
    assert len(hosts) == 2
    free = []
    for host in ecs.describe_container_instances(cluster=CLUSTER, containerInstances=hosts)["containerInstances"]:
        assert host["agentConnected"]
        host, = ec2.describe_instances(InstanceIds=[host["ec2InstanceId"]])["Reservations"][0]["Instances"]
        maximum = ec2.describe_instance_types(InstanceTypes=[host["InstanceType"]])["InstanceTypes"][0][
            "NetworkInfo"]["MaximumNetworkInterfaces"]
        free.append(maximum - len(host["NetworkInterfaces"]))
    print("EXISTING_HOST_NETWORK_SLOTS", sorted(free), flush=True)
    assert sorted(free) == [0, 1], "Changed placement shape"
    for digest in (BACK, FRONT, WORKER):
        x = ecr.batch_get_image(repositoryName=REPO, imageIds=[{"imageDigest": digest}])["images"]
        assert len(x) == 1 and x[0]["imageId"]["imageDigest"] == digest, "Rollback image not pullable"
    for name, digest in (("baseline-web", BACK), ("baseline-jobs", WORKER)):
        test_task = None
        family = ecs.register_task_definition(
            family="amaris-staging-dashboard-rollback-qa",
            executionRoleArn=td["executionRoleArn"],
            networkMode="awsvpc", requiresCompatibilities=["EC2"],
            runtimePlatform={"cpuArchitecture": "ARM64", "operatingSystemFamily": "LINUX"},
            containerDefinitions=[{
                "name": name, "image": f"{REGISTRY}{REPO}@{digest}", "essential": True,
                "cpu": 64, "memory": 192, "memoryReservation": 128,
                "entryPoint": ["python", "-c"],
                "command": ["import django, celery; from pathlib import Path; assert Path('/app/manage.py').is_file()"],
                "logConfiguration": {"logDriver": "json-file"},
            }],
        )["taskDefinition"]["taskDefinitionArn"]
        try:
            answer = ecs.run_task(cluster=CLUSTER, taskDefinition=family, launchType="EC2", count=1,
                                  startedBy="dashboard-rollback-" + os.environ["GITHUB_RUN_ID"][-9:],
                                  networkConfiguration=w["networkConfiguration"])
            assert len(answer.get("tasks", [])) == 1 and not answer.get("failures"), "Disposable placement unavailable"
            test_task = answer["tasks"][0]["taskArn"]
            for _ in range(50):
                row, = ecs.describe_tasks(cluster=CLUSTER, tasks=[test_task])["tasks"]
                if row["lastStatus"] == "STOPPED":
                    break
                time.sleep(4)
            assert row["lastStatus"] == "STOPPED"
            result, = row["containers"]
            assert result.get("exitCode") == 0 and result.get("imageDigest") == digest
            print("PASS_EXACT_ROLLBACK_BOOT", name, digest, flush=True)
        finally:
            if test_task:
                task, = ecs.describe_tasks(cluster=CLUSTER, tasks=[test_task])["tasks"]
                if task["lastStatus"] != "STOPPED":
                    ecs.stop_task(cluster=CLUSTER, task=test_task, reason="Bounded staging dashboard canary")
            ecs.deregister_task_definition(taskDefinition=family)
    print("PASS_STAGING_PREFLIGHT_NO_SERVICE_CHANGE")


if __name__ == "__main__":
    run()
