"""Roll out the verified Amaris letterhead on the existing staging hosts."""

import hashlib
import importlib.util
import os
from pathlib import Path
import re
import signal
import subprocess


root = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("staging_rollout", root / "private-consoles/activate-private-consoles.py")
roll = importlib.util.module_from_spec(spec)
spec.loader.exec_module(roll)
roll.BASE_WEB = "amaris-ecs-staging-alb-web:37"
roll.TAG = "AmarisLetterheadCeleryPause"
restore_original_jobs = roll.restore_jobs

repository = "110156539003.dkr.ecr.eu-north-1.amazonaws.com/amaris-staging-frontend"
old_backend = repository + "@sha256:d4adcd956772b023413fea16f0bc83c6646b94485295274648656a5b21e53e1f"
old_frontend = repository + "@sha256:8173369cf6d87707f155f2a4141259d5ce14f2168f559d13b84c0d619d69e375"
source = os.environ["LETTERHEAD_SHA"]
assert re.fullmatch(r"[0-9a-f]{40}", source)


def release_image(component):
    result, = roll.session.client("ecr").describe_images(
        repositoryName="amaris-staging-frontend", imageIds=[{"imageTag": f"letterhead-{component}-{source}"}],
    )["imageDetails"]
    digest = result["imageDigest"]
    assert re.fullmatch(r"sha256:[0-9a-f]{64}", digest)
    return repository + "@" + digest


def task_revision(state, updates):
    original = roll.ecs.describe_task_definition(taskDefinition=state["taskDefinition"])["taskDefinition"]
    fields = roll.ecs.meta.service_model.operation_model("RegisterTaskDefinition").input_shape.members
    definition = {key: value for key, value in original.items() if key in fields}
    containers = {row["name"]: row for row in definition["containerDefinitions"]}
    for name, (old, new) in updates.items():
        container = containers[name]
        assert container["image"] == old, f"Unexpected baseline image for {name}"
        container["image"] = new
        if name != "frontend":
            entry = container["entryPoint"]
            assert entry[:2] == ["/bin/sh", "-ec"]
            entry[2], count = re.subn(r"export RELEASE_GIT_SHA=[0-9a-f]{40}\n", f"export RELEASE_GIT_SHA={source}\n", entry[2])
            assert count == 1 and "export PAYSTACK_ENABLED=false" in entry[2]
    definition["tags"] = [{"key": "Environment", "value": "staging"}, {"key": "ReleaseGitSha", "value": source}]
    return roll.ecs.register_task_definition(**definition)["taskDefinition"]["taskDefinitionArn"]


def verify_letterhead(task, _mode):
    instance, = roll.ecs.describe_container_instances(
        cluster=roll.CLUSTER, containerInstances=[task["containerInstanceArn"]],
    )["containerInstances"]
    host = instance["ec2InstanceId"]
    assert host in roll.HOSTS
    policies = Path(os.environ["LETTERHEAD_SOURCE_DIR"]) / "frontend/public/policies"
    digests = [hashlib.sha256((policies / f"{name}-policy.pdf").read_bytes()).hexdigest() for name in ("payment", "working")]
    subprocess.run(["bash", "deploy/aws/ecs/run-on-host.sh", host, str(root / "verify-staging-letterhead.sh"),
                    task["taskArn"].rsplit("/", 1)[-1], *digests], check=True, timeout=120)
    return host


def main():
    assert roll.session.client("sts").get_caller_identity()["Account"] == roll.ACCOUNT
    if os.environ.get("AMARIS_RECOVER_LETTERHEAD") == "1":
        state = roll.service(roll.JOBS)
        if roll.marker(state) == roll.RUN and not state["taskDefinition"].endswith("/" + roll.BASE_JOBS):
            roll.ecs.update_service(cluster=roll.CLUSTER, service=roll.JOBS,
                                    taskDefinition=roll.BASE_JOBS, desiredCount=1)
        restore_original_jobs()
        return
    web = roll.service(roll.WEB)
    jobs = roll.service(roll.JOBS)
    assert roll.steady(web, roll.BASE_WEB, 2) and roll.steady(jobs, roll.BASE_JOBS, 1)
    backend, frontend = release_image("backend"), release_image("frontend")
    web_revision = task_revision(web, {"backend": (old_backend, backend), "frontend": (old_frontend, frontend)})
    jobs_revision = task_revision(jobs, {name: (old_backend, backend) for name in ("celery-worker", "celery-beat")})

    def resume_jobs():
        state = roll.service(roll.JOBS)
        if roll.marker(state) != roll.RUN or not roll.steady(roll.service(roll.WEB), web_revision, 2):
            restore_original_jobs()
            return
        assert state["desiredCount"] == 0
        try:
            roll.ecs.update_service(cluster=roll.CLUSTER, service=roll.JOBS, taskDefinition=jobs_revision, desiredCount=1)

            def healthy():
                if not roll.steady(roll.service(roll.JOBS), jobs_revision, 1):
                    return False
                rows = roll.tasks(roll.JOBS)
                return len(rows) == 1 and {row["name"] for row in rows[0]["containers"]
                    if row["lastStatus"] == "RUNNING" and row.get("healthStatus") == "HEALTHY"
                    and row.get("imageDigest") == backend.split("@", 1)[1]} == {"celery-worker", "celery-beat"}

            roll.wait(275, "Staging notification worker and Beat did not become healthy on the letterhead image.", healthy)
            roll.ecs.untag_resource(resourceArn=state["serviceArn"], tagKeys=[roll.TAG])
            print("PASS: staged notification worker and Beat are healthy on the letterhead image.", flush=True)
        except BaseException:
            roll.ecs.update_service(cluster=roll.CLUSTER, service=roll.JOBS, taskDefinition=jobs["taskDefinition"], desiredCount=1)
            restore_original_jobs()
            raise

    roll.verify_admin = verify_letterhead
    roll.restore_jobs = resume_jobs
    roll.promote(web_revision, web)
    assert roll.steady(roll.service(roll.JOBS), jobs_revision, 1)
    print("PASS: both public staging replicas, notification worker and Beat are on the verified letterhead release.")


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, roll.terminate)
    main()
