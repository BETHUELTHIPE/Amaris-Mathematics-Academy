import base64
import json
import re
import subprocess
import time

import boto3
from provision import ACCOUNT, CLUSTER, REGION, require


def main():
    session = boto3.Session(region_name=REGION)
    require(session.client("sts").get_caller_identity()["Account"] == ACCOUNT, "Unexpected account")
    ecs, ssm = session.client("ecs"), session.client("ssm")
    tasks = ecs.list_tasks(cluster=CLUSTER, serviceName="amaris-staging-singleton-jobs")["taskArns"]
    task, = ecs.describe_tasks(cluster=CLUSTER, tasks=tasks)["tasks"]
    require(task["lastStatus"] == "RUNNING", "No running staging worker")
    container, = [c for c in task["containers"] if c["name"] == "celery-worker"]
    runtime = container["runtimeId"]
    require(re.fullmatch("[a-f0-9]{64}", runtime), "Unexpected runtime ID")
    instance, = ecs.describe_container_instances(cluster=CLUSTER, containerInstances=[task["containerInstanceArn"]])["containerInstances"]
    host = instance["ec2InstanceId"]
    from pathlib import Path
    encoded = base64.b64encode(Path(__file__).with_name("worker_host_readback.py").read_bytes()).decode()
    cmd = f"printf '%s' {encoded} | base64 -d | python3 - {runtime}"
    cid = ssm.send_command(InstanceIds=[host], DocumentName="AWS-RunShellScript",
                           Parameters={"commands": [cmd], "executionTimeout": ["20"]},
                           TimeoutSeconds=30)["Command"]["CommandId"]
    for _ in range(15):
        try:
            result = ssm.get_command_invocation(CommandId=cid, InstanceId=host)
        except ssm.exceptions.InvocationDoesNotExist:
            result = {}
        if result.get("Status") == "Success":
            print(result["StandardOutputContent"])
            return
        time.sleep(2)
    raise SystemExit("Worker readback did not return")


if __name__ == "__main__":
    main()
