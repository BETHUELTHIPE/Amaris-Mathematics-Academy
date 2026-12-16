"""Overlay only the task ledger onto the exact currently running staging images."""

import json
import os
import re
import subprocess
import tempfile
from pathlib import Path

ACCOUNT = "110156539003"
REGION = "eu-north-1"
CLUSTER = "amaris-ecs-staging"
STAGING = {
    "web": (
        "amaris-web-staging-stateless", "amaris-staging-admin-native-monitoring-full-candidate:14", "backend",
        "sha256:5d5e3f726f41056161a9785a9814dd4dc2ea2a4ca87ff992403e726d41bfb20c",
    ),
    "jobs": (
        "amaris-staging-singleton-jobs", "amaris-ecs-staging-singleton-jobs:19", "celery-worker",
        "sha256:8a02f416195ae50d96380deb61ce96ea048b71cf08a7fc305baa32147ecdf4a6",
    ),
    "school": (
        "amaris-staging-school-upload-worker", "amaris-staging-school-upload-worker:2", "backend",
        "sha256:e1ec48a5f1b7b9e25d05ff8452d1b575bc26bedb1eab5365d11f02ec4f4246f4",
    ),
}
ROOT = Path(__file__).resolve().parents[2]


def output(*args):
    return subprocess.check_output(args, text=True).strip()


def aws(*args):
    return json.loads(output("aws", *args, "--region", REGION, "--output", "json"))


def require(condition, message):
    if not condition:
        raise SystemExit(message)


def replace_once(text, before, after):
    require(text.count(before) == 1, "Expected source anchor missing from live staging image")
    return text.replace(before, after)


def main():
    part = os.environ["CELERY_RELEASE_PART"]
    service_name, revision, name, digest = STAGING[part]
    require(aws("sts", "get-caller-identity")["Account"] == ACCOUNT, "Unexpected AWS account")
    service, = aws("ecs", "describe-services", "--cluster", CLUSTER, "--services", service_name)["services"]
    require(service["taskDefinition"].split("/")[-1] == revision, "Checked staging revision changed")
    task = aws("ecs", "describe-task-definition", "--task-definition", service["taskDefinition"])["taskDefinition"]
    container, = [c for c in task["containerDefinitions"] if c["name"] == name]
    image = container["image"]
    require(
        image.startswith(f"{ACCOUNT}.dkr.ecr.{REGION}.amazonaws.com/") and image.endswith("@" + digest),
        "Unexpected live staging base image",
    )
    if recovered := os.environ.get("CELERY_HISTORY_RECOVERED_BASE"):
        require(part in {"jobs", "school"} and re.fullmatch(r"sha256:[a-f0-9]{64}", recovered),
                "Invalid restored worker image")
        image = f"{ACCOUNT}.dkr.ecr.{REGION}.amazonaws.com/amaris-staging-frontend@{recovered}"
    subprocess.run(["docker", "pull", image], check=True)
    base = output("docker", "create", "--network", "none", image)
    try:
        workdir = output("docker", "image", "inspect", "--format", "{{.Config.WorkingDir}}", image)
        require(workdir == "/app", "Unexpected Django image working directory")
        with tempfile.TemporaryDirectory() as scratch:
            root = Path(scratch)
            overlay = root / "overlay"

            def stage(path, content):
                target = overlay / path
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(content.encode() if isinstance(content, str) else content)

            def copy_from_base(path):
                destination = root / Path(path).name
                subprocess.run(["docker", "cp", f"{base}:{workdir}/{path}", str(destination)], check=True)
                return destination.read_text()

            def copy_from_source(path):
                stage(path, (ROOT / "backend" / path).read_bytes())

            for file in ("celery_history.py", "celery_history_config.py"):
                copy_from_source("amaris_cms/" + file)
            settings = "amaris_cms/settings.py"
            original = copy_from_base(settings)
            stage(settings, original + (
                "\nfrom amaris_cms.celery_history_config import configure_celery_history  # noqa: E402\n"
                "configure_celery_history(DATABASES)\n"
            ))
            celery = "amaris_cms/celery.py"
            original = copy_from_base(celery)
            stage(celery, original + "\nfrom amaris_cms import celery_history as _celery_history  # noqa: E402,F401\n")
            stage("amaris_cms/celery-history-rds-ca.pem", Path(os.environ["RDS_CA_FILE"]).read_bytes())
            if part == "web":
                admin = "amaris_cms/monitoring_admin.py"
                original = copy_from_base(admin)
                original = replace_once(
                    original, "from .celery_admin import task_inventory",
                    "from .celery_admin import task_inventory\nfrom .celery_history import recent_runs",
                )
                line = '**task_inventory(live=request.method == "GET" and request.GET.get("live") == "1"),'
                stage(admin, replace_once(
                    original, line,
                    line + '\n                "history": recent_runs(request.GET) if request.method == "GET" else None,',
                ))
                template = "templates/admin/amaris_automated_tasks.html"
                current = copy_from_base(template)
                desired = (ROOT / "backend" / template).read_text()
                section = desired[desired.index("<section"):desired.index('<div class="card mt-3">')]
                position = current.index('<div class="card mt-3">')
                stage(template, current[:position] + section + current[position:])
                copy_from_source("tests/test_celery_admin.py")

            dockerfile = f"FROM {image}\nCOPY overlay/ {workdir}/\n"
            if part in {"jobs", "school"}:
                # Match the already validated Restic binary in the live web image.
                verified_web = (
                    f"{ACCOUNT}.dkr.ecr.{REGION}.amazonaws.com/amaris-staging-frontend"
                    "@sha256:5d5e3f726f41056161a9785a9814dd4dc2ea2a4ca87ff992403e726d41bfb20c"
                )
                subprocess.run(["docker", "pull", verified_web], check=True)
                reference = output("docker", "create", "--network", "none", verified_web)
                try:
                    subprocess.run(["docker", "cp", f"{reference}:/usr/local/bin/restic", str(root / "restic")], check=True)
                finally:
                    subprocess.run(["docker", "rm", reference], check=True, stdout=subprocess.DEVNULL)
                dockerfile += "COPY --chmod=0755 restic /usr/local/bin/restic\n"
            if part == "jobs":
                original_user = output("docker", "image", "inspect", "--format", "{{.Config.User}}", image) or "root"
                require(re.fullmatch(r"[A-Za-z0-9_:-]+", original_user), "Unexpected Celery container user")
                site_packages = "/usr/local/lib/python3.13/site-packages"
                dockerfile += (
                    "USER root\n"
                    "RUN apt-get update "
                    "&& apt-get install -y --no-install-recommends --only-upgrade libc-bin libc6 login.defs passwd "
                    f"&& rm -rf /var/lib/apt/lists/* {site_packages}/django {site_packages}/django-5.2.17.dist-info\n"
                    f"COPY --from={verified_web} {site_packages}/django/ {site_packages}/django/\n"
                    f"COPY --from={verified_web} {site_packages}/django-5.2.20.dist-info/ {site_packages}/django-5.2.20.dist-info/\n"
                    f"USER {original_user}\n"
                )
            (root / "Dockerfile").write_text(dockerfile)
            candidate = f"amaris-celery-history:{part}"
            subprocess.run([
                "docker", "build", "--network", "default" if part == "jobs" else "none",
                "--label", "org.opencontainers.image.revision=" + os.environ["CELERY_SOURCE_SHA"],
                "-t", candidate, scratch,
            ], check=True)
        require(output("docker", "image", "inspect", "--format", "{{.Architecture}}", candidate) == "arm64",
                "Candidate architecture changed")
    finally:
        subprocess.run(["docker", "rm", base], check=True, stdout=subprocess.DEVNULL)


if __name__ == "__main__":
    main()
