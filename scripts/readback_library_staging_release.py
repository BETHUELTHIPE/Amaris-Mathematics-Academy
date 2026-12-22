"""Read-only ECS release preflight, no secret values or infrastructure writes."""
import json
import os
import re
import boto3

ACCOUNT = "110156539003"
REGION = "eu-north-1"
CLUSTER = "amaris-ecs-staging"
SERVICE = "amaris-web-staging-stateless"

def main():
    if os.environ["AMARIS_LIVE_QA_ENVIRONMENT"] != "staging":
        raise RuntimeError("Staging only")
    if boto3.client("sts", region_name=REGION).get_caller_identity()["Account"] != ACCOUNT:
        raise RuntimeError("Wrong account")
    ecs = boto3.client("ecs", region_name=REGION)
    svc = ecs.describe_services(cluster=CLUSTER, services=[SERVICE])["services"][0]
    definition = ecs.describe_task_definition(taskDefinition=svc["taskDefinition"])["taskDefinition"]
    tasks = ecs.describe_tasks(cluster=CLUSTER, tasks=ecs.list_tasks(cluster=CLUSTER, serviceName=SERVICE, desiredStatus="RUNNING")["taskArns"])["tasks"]
    print("RELEASE_READBACK:", json.dumps({
        "task_definition": svc["taskDefinition"].rsplit("/",1)[-1],
        "desired": svc["desiredCount"], "running": svc["runningCount"], "pending": svc["pendingCount"],
        "controller": svc["deploymentController"]["type"], "configuration": svc["deploymentConfiguration"],
        "deployments": [{"status": d["status"], "state": d.get("rolloutState"), "running": d["runningCount"]} for d in svc["deployments"]],
        "task_role": bool(definition.get("taskRoleArn")), "runtime": definition.get("runtimePlatform"),
        "containers": [{"name": c["name"], "image": c["image"], "cpu": c.get("cpu"), "memory": c.get("memory"), "reservation": c.get("memoryReservation")} for c in definition["containerDefinitions"]],
        "live_images": [{"name": c["name"], "image": c.get("image"), "digest": c.get("imageDigest")} for t in tasks for c in t["containers"]],
        "curriculum_bucket_bound": any(e["name"] == "AMARIS_MATH_CURRICULUM_BUCKET" for c in definition["containerDefinitions"] if c["name"] == "backend" for e in c.get("environment", []) + c.get("secrets", [])),
        "hosts": len(ecs.list_container_instances(cluster=CLUSTER, status="ACTIVE")["containerInstanceArns"])
    }))
    ecr = boto3.client("ecr", region_name=REGION)
    for container in definition["containerDefinitions"]:
        if container["name"] in ("backend", "frontend"):
            digest = container["image"].rsplit("@",1)[-1]
            info = ecr.describe_images(repositoryName="amaris-staging-frontend", imageIds=[{"imageDigest":digest}])["imageDetails"][0]
            print("LIVE_SOURCE_TAGS:", container["name"], json.dumps(info.get("imageTags", [])))
    ids = ecs.list_container_instances(cluster=CLUSTER, status="ACTIVE")["containerInstanceArns"]
    instances = ecs.describe_container_instances(cluster=CLUSTER, containerInstances=ids)["containerInstances"]
    print("HOST_CAPACITY:", json.dumps([{"connected":i["agentConnected"], "running":i["runningTasksCount"],
        "remaining":{r["name"]:r.get("integerValue") for r in i["remainingResources"] if r["name"] in ("CPU","MEMORY")},
        "registered":{r["name"]:r.get("integerValue") for r in i["registeredResources"] if r["name"] in ("CPU","MEMORY")}}
        for i in instances]))
    if svc["desiredCount"] != 2 or svc["runningCount"] != 2 or svc["pendingCount"] or len(svc["deployments"]) != 1:
        raise RuntimeError("Staging not stable")
if __name__ == "__main__":
    main()
