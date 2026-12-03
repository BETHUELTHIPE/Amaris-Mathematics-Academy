"""Publish the verified About-only frontend on the existing staging ECS service."""

import importlib.util
import os
from pathlib import Path
import re
import signal
import subprocess

BASELINE = "amaris-ecs-staging-alb-web:36"
SOURCE = "8950ce9b97248649bbe6d26e4dd5fa9f2073d6b7"
REPOSITORY = "110156539003.dkr.ecr.eu-north-1.amazonaws.com/amaris-staging-frontend"
APP_FILE = Path(__file__).with_name("verify-about-candidate.sh")
ROLL_FILE = Path(__file__).with_name("private-consoles") / "activate-private-consoles.py"
spec = importlib.util.spec_from_file_location("staging_rollout", ROLL_FILE)
roll = importlib.util.module_from_spec(spec)
spec.loader.exec_module(roll)
roll.BASE_WEB = BASELINE
roll.TAG = "AmarisAboutReleaseCeleryPause"
verify_existing_console = roll.verify_admin
restore_existing_jobs = roll.restore_jobs


def verified_image():
    result, = roll.session.client("ecr").describe_images(
        repositoryName="amaris-staging-frontend",
        imageIds=[{"imageTag": f"about-frontend-{SOURCE}"}],
    )["imageDetails"]
    digest = result["imageDigest"]
    assert re.fullmatch(r"sha256:[a-f0-9]{64}", digest)
    return f"{REPOSITORY}@{digest}"


def register_web(web, image):
    original = roll.ecs.describe_task_definition(taskDefinition=web["taskDefinition"])["taskDefinition"]
    fields = roll.ecs.meta.service_model.operation_model("RegisterTaskDefinition").input_shape.members
    definition = {key: value for key, value in original.items() if key in fields}
    frontend, = [row for row in definition["containerDefinitions"] if row["name"] == "frontend"]
    assert frontend["image"] == f"{REPOSITORY}@sha256:6c4ed13184d437c6e4a354d6dc6c822bc514fdf70e6454272274891c702b328c"
    frontend["image"] = image
    definition["tags"] = [{"key": "Environment", "value": "staging"}, {"key": "Purpose", "value": "about-frontend"}]
    return roll.ecs.register_task_definition(**definition)["taskDefinition"]["taskDefinitionArn"]


def verify_about_and_consoles(task, mode):
    host = verify_existing_console(task, mode)
    subprocess.run(
        ["bash", "deploy/aws/ecs/run-on-host.sh", host, str(APP_FILE), task["taskArn"].rsplit("/", 1)[-1]],
        check=True, timeout=115,
    )
    return host


def resume_when_slot_is_free():
    state = roll.service(roll.JOBS)
    if roll.marker(state) != roll.RUN or state["desiredCount"] != 0:
        restore_existing_jobs()
        return

    def available_hosts():
        ec2 = roll.session.client("ec2")
        return [
            node["InstanceId"]
            for reservation in ec2.describe_instances(InstanceIds=sorted(roll.HOSTS))["Reservations"]
            for node in reservation["Instances"]
            if node["State"]["Name"] == "running" and len(node["NetworkInterfaces"]) < 3
        ]

    try:
        eligible = roll.wait(95, "Waiting for AWS to release the staging network interfaces.", available_hosts)
    except RuntimeError:
        restore_existing_jobs()
        return
    original = next((rule["expression"] for rule in state.get("placementConstraints", [])
                     if rule["type"] == "memberOf"), "")
    if original and not any(host in original for host in eligible):
        host = eligible[0]
        roll.ecs.update_service(
            cluster=roll.CLUSTER, service=roll.JOBS, desiredCount=1,
            placementConstraints=[{"type": "memberOf", "expression": f"ec2InstanceId in ['{host}']"}],
        )
        print("The original staging worker and Beat will resume on the existing host with a free interface.", flush=True)
    restore_existing_jobs()


def main():
    assert roll.session.client("sts").get_caller_identity()["Account"] == roll.ACCOUNT
    roll.restore_jobs = resume_when_slot_is_free
    roll.verify_admin = verify_about_and_consoles
    if os.environ.get("AMARIS_RECOVER_ABOUT") == "1":
        roll.restore_jobs()
        return
    web = roll.service(roll.WEB)
    assert roll.steady(web, BASELINE, 2) and roll.steady(roll.service(roll.JOBS), roll.BASE_JOBS, 1)
    image = verified_image()
    revision = register_web(web, image)
    roll.promote(revision, web)
    print("PASS: the About page and existing private consoles are verified on both deployed staging replicas.", flush=True)


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, roll.terminate)
    main()
