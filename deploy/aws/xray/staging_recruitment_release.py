"""Release the tested recruitment backend on the two existing staging hosts."""

import os
from pathlib import Path
import runpy
import subprocess
import sys
import time

HERE = Path(__file__).resolve().parent
BASELINE_WEB = "amaris-ecs-staging-alb-web:33"
BASELINE_JOBS = "amaris-ecs-staging-singleton-jobs:13"
BASELINE_SHA = "32c416cf256bf8ca69b680de7ccefdd58d2a24c5"
BASELINE_BACKEND = "sha256:1491892e106f06c4a970deb187338b2274a7ac70788380cc3dba15e5e8a66c89"
FRONTEND = "sha256:6c4ed13184d437c6e4a354d6dc6c822bc514fdf70e6454272274891c702b328c"
ADMIN_EMAILS = "TUTOR_APPLICATION_ADMIN_EMAILS"
ADMIN_ORIGIN = "TUTOR_APPLICATION_ADMIN_BASE_URL"


def configure_runtime(container):
    values = {ADMIN_EMAILS: os.environ[ADMIN_EMAILS], ADMIN_ORIGIN: "https://16.171.164.5"}
    assert not any(row["name"] in values for row in container.get("secrets", []))
    container["environment"] = [row for row in container.get("environment", []) if row["name"] not in values]
    container["environment"] += [{"name": key, "value": value} for key, value in values.items()]


def configure_release_tools():
    def replace(path, *pairs):
        path = Path(path)
        source = path.read_text()
        for before, after in pairs:
            assert source.count(before) == 1, f"Unexpected release tool version: {path.name}"
            source = source.replace(before, after)
        compile(source, str(path), "exec")
        path.write_text(source)

    for name in ("ecs-release.py", "ecs-configure.py"):
        replace(
            HERE / name,
            ("amaris-ecs-staging-alb-web:24", BASELINE_WEB),
            ("e6b9d3858039aff9f5d1ec78241218421724d1a2", BASELINE_SHA),
            ("sha256:ad7ca1d547290b8d3c3096769a781bc711a057915020a11d1a0b86596ceec5f7", FRONTEND),
        )
    replace(
        HERE / "ecs-existing-host-rollout.py",
        ("amaris-ecs-staging-singleton-jobs:11", BASELINE_JOBS),
        ("sha256:34599d56326eb9d49b5b10f50a3df879887a227671fa1eff474e4e042b322299", BASELINE_BACKEND),
        ('    previous_candidate = release["BASE_WEB"].rsplit(":", 1)[0] + ":25"', '    previous_candidate = release["BASE_WEB"]'),
        ('f"xray-backend-{sha}"', 'f"ecs-only-backend-{sha}"'),
        ('"sha256:4e4d9c4b3e428669be36a6ccc6c853e8d551d3de139d7d1dd8f96b0a7ecd4309"', 'os.environ["BACKEND_RELEASE_DIGEST"]'),
        ('    return ecs.register_task_definition(**task, tags=[',
         '    from staging_recruitment_release import configure_runtime\n'
         '    configure_runtime(backend)\n'
         '    return ecs.register_task_definition(**task, tags=['),
        ("        run_native(env)",
         '        subprocess.run([sys.executable, str(HERE / "staging_recruitment_release.py"), "migrate"], env=env, check=True)\n'
         "        run_native(env)"),
    )
    subprocess.run([sys.executable, str(HERE / "ecs-configure.py")], check=True)
    replace(
        "deploy/aws/paystack/staging-native-rollout.py",
        ('placementConstraints=constraints if spare == "existing" else [],', 'placementConstraints=[],'),
        ('placement_changed = spare != "existing"', 'placement_changed = True'),
    )
    replace(
        "deploy/aws/paystack/staging-green-probe.py",
        ('for route in student/library tutor/library; do', 'for route in student/library tutor/library tutor-applications; do'),
    )


def migrate(tools):
    ecs, cluster = tools["ecs"], tools["CLUSTER"]
    web = tools["service"](tools["WEB"], BASELINE_WEB, 2)
    tools["service"](tools["JOBS"], BASELINE_JOBS, 0)
    task = tools["definition"](os.environ["CANDIDATE_TASK"])
    task["family"] = "amaris-ecs-staging-recruitment-migrate"
    backend, = (row for row in task["containerDefinitions"] if row["name"] == "backend")
    for key in ("healthCheck", "portMappings", "dependsOn", "links"):
        backend.pop(key, None)
    backend["command"] = ["python", "-c", (HERE / "staging_recruitment_migrate.py").read_text()]
    task["containerDefinitions"] = [backend]
    definition = ecs.register_task_definition(**task)["taskDefinition"]["taskDefinitionArn"]
    result = ecs.run_task(
        cluster=cluster, taskDefinition=definition, launchType="EC2", count=1,
        networkConfiguration=web["networkConfiguration"], startedBy=f"recruitment-{os.environ['GITHUB_RUN_ID']}",
    )
    assert not result["failures"] and len(result["tasks"]) == 1, "Unable to place migration on existing staging hosts"
    arn = result["tasks"][0]["taskArn"]
    try:
        deadline = time.monotonic() + 240
        while time.monotonic() < deadline:
            row, = ecs.describe_tasks(cluster=cluster, tasks=[arn])["tasks"]
            if row["lastStatus"] == "STOPPED":
                container, = row["containers"]
                assert container.get("exitCode") == 0, "Staging migration or administrator permission check failed"
                print("PASS: staging migration and administrator permissions verified.", flush=True)
                return
            time.sleep(5)
        raise RuntimeError("Staging migration timed out")
    finally:
        row, = ecs.describe_tasks(cluster=cluster, tasks=[arn])["tasks"]
        if row["lastStatus"] != "STOPPED":
            ecs.stop_task(cluster=cluster, task=arn, reason="Recruitment migration timeout")


def upgrade_jobs(tools):
    ecs, cluster, service = tools["ecs"], tools["CLUSTER"], tools["JOBS"]
    state = tools["service"](service, BASELINE_JOBS, 1)
    old = state["taskDefinition"]
    assert state["deploymentConfiguration"]["minimumHealthyPercent"] == 0
    assert state["deploymentConfiguration"]["maximumPercent"] == 100
    task = tools["definition"](old)
    assert task["taskRoleArn"].endswith(":role/amaris-staging-celery-xray")
    assert {row["name"] for row in task["containerDefinitions"]} == {"celery-worker", "celery-beat"}
    for row in task["containerDefinitions"]:
        tools["tracing_container"](
            row, tools["REPOSITORY"] + "@" + os.environ["BACKEND_RELEASE_DIGEST"], os.environ["BACKEND_SHA"],
        )
        configure_runtime(row)
    candidate = ecs.register_task_definition(**task)["taskDefinition"]["taskDefinitionArn"]
    wait_jobs = runpy.run_path(str(HERE / "homework-release.py"))["wait_jobs"]
    try:
        ecs.update_service(cluster=cluster, service=service, taskDefinition=candidate)
        wait_jobs(candidate, os.environ["BACKEND_RELEASE_DIGEST"])
    except BaseException:
        ecs.update_service(cluster=cluster, service=service, taskDefinition=old, desiredCount=1)
        wait_jobs(old, BASELINE_BACKEND)
        raise
    print("PASS: staging Worker and Beat are healthy on the verified recruitment image.", flush=True)


def recover(tools):
    ecs = tools["ecs"]
    state, = ecs.describe_services(cluster=tools["CLUSTER"], services=[tools["JOBS"]], include=["TAGS"])["services"]
    marker = f"{os.environ['GITHUB_RUN_ID']}-{os.environ['GITHUB_RUN_ATTEMPT']}"
    if {"key": "AmarisXRayCeleryPauseRun", "value": marker} in state.get("tags", []):
        subprocess.run([sys.executable, str(HERE / "ecs-existing-host-rollout.py"), "restore"], check=True)


def main():
    if sys.argv[1] == "configure":
        configure_release_tools()
        return
    tools = runpy.run_path(str(HERE / "ecs-release.py"))
    assert tools["session"].client("sts").get_caller_identity()["Account"] == tools["ACCOUNT"]
    {"migrate": migrate, "jobs": upgrade_jobs, "recover": recover}[sys.argv[1]](tools)


if __name__ == "__main__":
    main()
