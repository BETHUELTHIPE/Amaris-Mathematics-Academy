"""Verify and deploy a configuration-only web revision on the two existing staging hosts."""

import os
from pathlib import Path
import signal
import subprocess
import time
from urllib.request import urlopen

import boto3

ACCOUNT = "110156539003"
REGION = "eu-north-1"
CLUSTER = "amaris-ecs-staging"
WEB = "amaris-web-staging-stateless"
JOBS = "amaris-staging-singleton-jobs"
BASE_WEB = "amaris-ecs-staging-alb-web:34"
BASE_JOBS = "amaris-ecs-staging-singleton-jobs:14"
HOSTS = {"i-02855f007d15af597", "i-04918fba31c9802e5"}
ORIGIN = "https://16.171.164.5"
TAG = "AmarisPrivateConsolesCeleryPause"
RUN = f"{os.environ['GITHUB_RUN_ID']}-{os.environ['GITHUB_RUN_ATTEMPT']}"
HOOK = "POST_TEST_TRAFFIC_SHIFT"
TERMINAL = {"SUCCESSFUL", "STOPPED", "ROLLBACK_SUCCESSFUL", "ROLLBACK_FAILED"}
ROLLBACK = {"STOP_REQUESTED", "ROLLBACK_REQUESTED", "ROLLBACK_IN_PROGRESS"}

session = boto3.Session(region_name=REGION)
ecs = session.client("ecs")
alb = session.client("elbv2")


def wait(seconds, description, predicate):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if result := predicate():
            return result
        time.sleep(5)
    raise RuntimeError(description)


def service(name):
    info, = ecs.describe_services(cluster=CLUSTER, services=[name], include=["TAGS"])["services"]
    assert info["status"] == "ACTIVE"
    return info


def steady(info, task, count):
    return (info["taskDefinition"].endswith("/" + task.rsplit("/", 1)[-1])
            and info["desiredCount"] == info["runningCount"] == count
            and info["pendingCount"] == 0 and len(info["deployments"]) == 1)


def details(arns):
    return ecs.describe_tasks(cluster=CLUSTER, tasks=arns)["tasks"] if arns else []


def tasks(name):
    return details(ecs.list_tasks(cluster=CLUSTER, serviceName=name, desiredStatus="RUNNING")["taskArns"])


def website_ready():
    with urlopen(ORIGIN + "/health/ready", timeout=10) as response:
        return response.status == 200


def healthy_web_rows(revision):
    rows = [r for r in tasks(WEB) if r["taskDefinitionArn"] == revision]
    if len(rows) == 2 and all(r["lastStatus"] == "RUNNING" and r["healthStatus"] == "HEALTHY" for r in rows):
        return rows
    return None


def verify_admin(task, mode):
    instance, = ecs.describe_container_instances(
        cluster=CLUSTER, containerInstances=[task["containerInstanceArn"]],
    )["containerInstances"]
    host = instance["ec2InstanceId"]
    assert host in HOSTS
    check = Path(__file__).with_name("verify-private-console-admin.sh")
    subprocess.run(["bash", "deploy/aws/ecs/run-on-host.sh", host, str(check), task["taskArn"].rsplit("/", 1)[-1], mode],
                   check=True, timeout=120)
    return host


def prepare(web):
    original = ecs.describe_task_definition(taskDefinition=web["taskDefinition"])["taskDefinition"]
    fields = ecs.meta.service_model.operation_model("RegisterTaskDefinition").input_shape.members
    definition = {key: value for key, value in original.items() if key in fields}
    backend, = [row for row in definition["containerDefinitions"] if row["name"] == "backend"]
    config = {
        "MONITORING_CONSOLE_ENABLED": "true",
        "MONITORING_GRAFANA_URL": "http://10.86.0.202:3000",
        "MONITORING_PROMETHEUS_URL": "http://10.86.0.202:9090",
        "MONITORING_FLOWER_URL": "http://10.86.0.202:5555",
    }
    key = "MONITORING_FLOWER_BASIC_AUTH"
    backend["environment"] = [r for r in backend.get("environment", []) if r["name"] not in config and r["name"] != key]
    backend["environment"] += [{"name": name, "value": value} for name, value in config.items()]
    assert not any(row["name"] in config for row in backend.get("secrets", []))
    backend["secrets"] = [r for r in backend.get("secrets", []) if r["name"] != key]
    backend["secrets"].append({
        "name": key, "valueFrom": f"arn:aws:ssm:{REGION}:{ACCOUNT}:parameter/amaris/staging/monitoring/flower-basic-auth",
    })
    definition["tags"] = [{"key": "Environment", "value": "staging"}, {"key": "Purpose", "value": "private-admin-consoles"}]
    return ecs.register_task_definition(**definition)["taskDefinition"]["taskDefinitionArn"]


def canary(revision, web):
    started = "private-console-" + RUN
    # Use the exact candidate backend configuration without starting a second
    # copy of the frontend merely to test the Django Admin proxy.
    registered = ecs.describe_task_definition(taskDefinition=revision)["taskDefinition"]
    fields = ecs.meta.service_model.operation_model("RegisterTaskDefinition").input_shape.members
    probe = {key: value for key, value in registered.items() if key in fields}
    probe["family"] = "amaris-staging-private-consoles-canary"
    backend, = [row for row in probe["containerDefinitions"] if row["name"] == "backend"]
    for field in ("dependsOn", "links"):
        backend.pop(field, None)
    probe["containerDefinitions"] = [backend]
    canary_revision = ecs.register_task_definition(**probe)["taskDefinition"]["taskDefinitionArn"]
    arns = []
    try:
        launched = ecs.run_task(cluster=CLUSTER, taskDefinition=canary_revision, launchType="EC2", count=1,
                                networkConfiguration=web["networkConfiguration"], startedBy=started, clientToken=started)
        arns = [t["taskArn"] for t in launched["tasks"]]
        assert not launched["failures"] and len(arns) == 1, "No spare ENI is available for the isolated console check."
        def running():
            row, = details(arns)
            if row["lastStatus"] == "STOPPED":
                print("Canary stopped:", row.get("stopCode"), flush=True)
                raise RuntimeError("The isolated ECS task failed to start.")
            return row if row["lastStatus"] == "RUNNING" and row["healthStatus"] == "HEALTHY" else None
        verify_admin(wait(265, "The isolated console test task did not become healthy.", running), "online")
    finally:
        for arn in arns:
            ecs.stop_task(cluster=CLUSTER, task=arn, reason="Private console candidate check complete")
        if arns:
            ecs.get_waiter("tasks_stopped").wait(cluster=CLUSTER, tasks=arns, WaiterConfig={"Delay": 5, "MaxAttempts": 35})
        ecs.deregister_task_definition(taskDefinition=canary_revision)
    print("PASS: all three tools worked with the candidate Django settings before pausing Celery.", flush=True)


def marker(info):
    return next((row["value"] for row in info.get("tags", []) if row["key"] == TAG), None)


def restore_jobs():
    state = service(JOBS)
    if marker(state) != RUN:
        return
    assert state["taskDefinition"].endswith("/" + BASE_JOBS)
    if state["desiredCount"] != 1:
        ecs.update_service(cluster=CLUSTER, service=JOBS, desiredCount=1)
    wait(250, "Celery worker and Beat did not return to steady state.", lambda: steady(service(JOBS), BASE_JOBS, 1))
    rows = tasks(JOBS)
    assert len(rows) == 1 and {c["name"] for c in rows[0]["containers"] if c["lastStatus"] == "RUNNING"} == {"celery-worker", "celery-beat"}
    ecs.untag_resource(resourceArn=state["serviceArn"], tagKeys=[TAG])
    print("PASS: restored the original Celery worker and Beat service.", flush=True)


def history():
    return ecs.list_service_deployments(cluster=CLUSTER, service=WEB, maxResults=20)["serviceDeployments"]


def deployment_state(ref):
    state, = ecs.describe_service_deployments(serviceDeploymentArns=[ref])["serviceDeployments"]
    return state


def healthy_targets(group):
    return sum(r["TargetHealth"]["State"] == "healthy"
               for r in alb.describe_target_health(TargetGroupArn=group)["TargetHealthDescriptions"])


def active_group(rule):
    value, = alb.describe_rules(RuleArns=[rule])["Rules"]
    action, = value["Actions"]
    if action.get("ForwardConfig"):
        name, = [r["TargetGroupArn"] for r in action["ForwardConfig"]["TargetGroups"] if r.get("Weight", 1) > 0]
        return name
    return action["TargetGroupArn"]


def promote(revision, web):
    config = web["deploymentConfiguration"]
    constraints = web["placementConstraints"]
    assert config["strategy"] == "BLUE_GREEN" and config["alarms"]["enable"] and config["alarms"]["rollback"]
    assert constraints == [{"type": "distinctInstance"}]
    assert any(HOOK in hook["lifecycleStages"] and hook["targetType"] == "PAUSE" for hook in config["lifecycleHooks"])
    cloudwatch = session.client("cloudwatch")
    alarms = cloudwatch.describe_alarms(AlarmNames=config["alarms"]["alarmNames"])["MetricAlarms"]
    assert len(alarms) == len(config["alarms"]["alarmNames"])
    assert all(r["StateValue"] == "OK" and r["ActionsEnabled"] for r in alarms)
    lb, = web["loadBalancers"]
    rules = lb["advancedConfiguration"]
    public, private = rules["productionListenerRule"], rules["testListenerRule"]
    old_group = active_group(public)
    green, = {lb["targetGroupArn"], rules["alternateTargetGroupArn"]} - {old_group}
    assert healthy_targets(old_group) == 2 and not healthy_targets(green)
    assert website_ready()

    before = {r["serviceDeploymentArn"] for r in history()}
    old = service(JOBS)
    assert steady(old, BASE_JOBS, 1) and marker(old) is None
    changed = False
    ref = None
    ecs.tag_resource(resourceArn=old["serviceArn"], tags=[{"key": TAG, "value": RUN}])
    try:
        ecs.update_service(cluster=CLUSTER, service=JOBS, desiredCount=0)
        print("Approved staging Celery pause started.", flush=True)
        wait(190, "Celery did not release the staging ECS slot.", lambda: steady(service(JOBS), BASE_JOBS, 0))
        ecs.update_service(cluster=CLUSTER, service=WEB, taskDefinition=revision, placementConstraints=[])
        changed = True

        def new_ref():
            found = [r["serviceDeploymentArn"] for r in history() if r["serviceDeploymentArn"] not in before]
            assert len(found) <= 1, "Concurrent staging deployment."
            return found[0] if found else None

        ref = wait(90, "ECS did not create a deployment record.", new_ref)

        def hook_id():
            state = deployment_state(ref)
            if state["status"] in TERMINAL | ROLLBACK:
                raise RuntimeError(f"Staging rollout stopped before private validation: {state['status']}")
            if state.get("lifecycleStage") != HOOK:
                return None
            ids = [h["hookId"] for h in state.get("lifecycleHookDetails", [])
                   if h.get("status") == "AWAITING_ACTION" and h.get("targetType") == "PAUSE"]
            return ids[0] if len(ids) == 1 else None

        hook = wait(440, "ECS never reached the private blue-green test hook.", hook_id)
        assert active_group(public) == old_group and active_group(private) == green
        assert healthy_targets(old_group) == healthy_targets(green) == 2
        rows = wait(30, "The two candidate tasks were not healthy.", lambda: healthy_web_rows(revision))
        assert {verify_admin(row, "paused") for row in rows} == HOSTS
        ecs.continue_service_deployment(serviceDeploymentArn=ref, hookId=hook, action="CONTINUE")
        print("PASS: both green replicas served private admin monitoring. Traffic shift released.", flush=True)

        def finished():
            status = deployment_state(ref)["status"]
            if status in (TERMINAL - {"SUCCESSFUL"}) | ROLLBACK:
                raise RuntimeError(f"ECS staging rollout returned {status}.")
            return (status == "SUCCESSFUL" and steady(service(WEB), revision, 2)
                    and active_group(public) == green and healthy_targets(green) == 2 and website_ready())

        wait(540, "The live staging blue-green deployment did not finish.", finished)
    except BaseException:
        if ref and deployment_state(ref)["status"] not in TERMINAL | ROLLBACK:
            ecs.stop_service_deployment(serviceDeploymentArn=ref, stopType="ROLLBACK")
        if changed and not steady(service(WEB), revision, 2):
            wait(420, "The staging rollback needs attention.", lambda: steady(service(WEB), BASE_WEB, 2))
        raise
    finally:
        try:
            if changed:
                ecs.update_service(cluster=CLUSTER, service=WEB, placementConstraints=constraints)
        finally:
            restore_jobs()

    assert service(WEB)["placementConstraints"] == constraints
    rows = healthy_web_rows(revision)
    assert rows and {verify_admin(row, "online") for row in rows} == HOSTS
    assert website_ready()
    print("PASS: Grafana, Prometheus and Flower are live in Django admin on both staging replicas.", flush=True)


def main():
    assert session.client("sts").get_caller_identity()["Account"] == ACCOUNT
    if os.environ.get("AMARIS_RECOVER_CONSOLES") == "1":
        restore_jobs()
        return
    web = service(WEB)
    assert steady(web, BASE_WEB, 2) and steady(service(JOBS), BASE_JOBS, 1)
    revision = prepare(web)
    canary(revision, web)
    promote(revision, web)


def terminate(signum, _frame):
    raise SystemExit(128 + signum)


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, terminate)
    main()

