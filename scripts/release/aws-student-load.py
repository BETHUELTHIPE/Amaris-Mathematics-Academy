"""Run bounded, read-only k6 student traffic against the AWS staging release."""

import json
import os
import re
import runpy
import secrets
import subprocess
import tempfile
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
fixture = runpy.run_path(str(Path(__file__).with_name("aws-student-browser-fixture.py")))
api, auth, project = (fixture[name] for name in ("api", "AUTH", "PROJECT"))
STAGES = (5, 10, 20)


def remove_student_profiles(run, created):
    cluster = "amaris-ecs-staging"
    service = "amaris-web-staging-stateless"
    commands = ["aws", "ecs"]
    args = ["--cluster", cluster, "--output", "json"]
    tasks = json.loads(subprocess.check_output([*commands, "list-tasks", *args, "--service-name", service,
                                               "--desired-status", "RUNNING", "--query", "taskArns"]))
    task, container_instance = json.loads(subprocess.check_output([
        *commands, "describe-tasks", *args, "--tasks", tasks[0],
        "--query", "tasks[0].[taskArn,containerInstanceArn]",
    ]))
    host = json.loads(subprocess.check_output([
        *commands, "describe-container-instances", *args, "--container-instances", container_instance,
        "--query", "containerInstances[0].ec2InstanceId",
    ]))
    if not re.fullmatch(r"i-[a-f0-9]+", host) or not task.startswith(
            "arn:aws:ecs:eu-north-1:110156539003:task/amaris-ecs-staging/"):
        raise RuntimeError("Invalid AWS staging cleanup location")
    with tempfile.TemporaryDirectory(dir=os.environ["RUNNER_TEMP"]) as directory:
        script = Path(directory) / "cleanup-student-profiles.sh"
        script.write_text(r'''#!/usr/bin/env bash
set -euo pipefail
task="arn:aws:ecs:eu-north-1:110156539003:task/amaris-ecs-staging/$1"
shift
backend="$(docker ps -q --filter label=com.amazonaws.ecs.container-name=backend --filter "label=com.amazonaws.ecs.task-arn=$task")"
[[ "$backend" =~ ^[a-f0-9]{12,64}$ ]]
docker exec -i "$backend" python - "$@" <<'PY'
import os, re, sys
from pathlib import Path
for item in Path('/proc/1/environ').read_bytes().split(b'\0'):
    if b'=' in item:
        key, value = item.split(b'=', 1)
        os.environ[os.fsdecode(key)] = os.fsdecode(value)
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'amaris_cms.settings')
import django
django.setup()
from django.apps import apps
from django.conf import settings
run, *users = sys.argv[1:]
assert settings.SUPABASE_PROJECT_REF == 'atyhhjwwxgzeurnwayay'
assert re.fullmatch(r'[0-9]+-[0-9]+', run) and 0 < len(users) <= 20
assert all(re.fullmatch(r'[a-f0-9-]{36}', value) for value in users)
model = apps.get_model('content', 'StudentRecord')
for index, uid in enumerate(users):
    model.objects.filter(supabase_user_id=uid, email=f'bethuelmoukangwe8+amaris-load-{run}-{index}@gmail.com').delete()
assert not model.objects.filter(supabase_user_id__in=users).exists()
print('Disposable staging student profiles cleaned up.')
PY
''', encoding="utf-8")
        subprocess.run(["bash", str(ROOT / "deploy/aws/ecs/run-on-host.sh"), host, str(script),
                        task.rsplit("/", 1)[-1], run, *created], check=True, timeout=125)


def main():
    run = f"{os.environ['GITHUB_RUN_ID']}-{os.environ['GITHUB_RUN_ATTEMPT']}"
    if not re.fullmatch(r"[0-9]+-[0-9]+", run):
        raise RuntimeError("Invalid staging load run identifier")
    access = os.environ["SUPABASE_ACCESS_TOKEN"]
    public = os.environ["QA_PUBLIC_KEY"]
    if not access or not public:
        raise RuntimeError("Protected staging Supabase Auth credentials are unavailable")
    keys = api(f"https://api.supabase.com/v1/projects/{project}/api-keys?reveal=true",
               {"Authorization": "Bearer " + access}, "Read staging Auth administrator key")
    key = next((row["api_key"] for row in keys if row.get("name") == "service_role"
                and row.get("api_key", "").startswith("eyJ")), None)
    if not key:
        raise RuntimeError("The staging Auth administrator key is unavailable")
    admin = {"apikey": key, "Authorization": "Bearer " + key}
    created = []
    tokens = []
    try:
        for index in range(max(STAGES)):
            email = f"bethuelmoukangwe8+amaris-load-{run}-{index}@gmail.com"
            password = secrets.token_urlsafe(44) + "!9aA"
            user = api(auth + "/admin/users", admin, "Create staging load identity", method="POST", statuses=(200, 201),
                       payload={"email": email, "password": password, "email_confirm": True, "user_metadata": {
                           "first_name": "Load Acceptance", "last_name": "Student", "amaris_load_run": run,
                       }})
            uid = user.get("id", "")
            if not re.fullmatch(r"[0-9a-f-]{36}", uid) or user.get("email", "").lower() != email:
                raise RuntimeError("Staging Auth returned an unexpected disposable identity")
            created.append(uid)
            session = api(auth + "/token?grant_type=password", {"apikey": public}, "Get staging load session",
                          method="POST", payload={"email": email, "password": password})
            if session["user"]["id"] != uid or not session["user"].get("email_confirmed_at"):
                raise RuntimeError("Staging Auth returned an unexpected load session")
            tokens.append(session["access_token"])
        print(f"Provisioned {len(tokens)} distinct disposable staging sessions.", flush=True)
        with tempfile.TemporaryDirectory(dir=os.environ["RUNNER_TEMP"]) as path:
            sessions = Path(path) / "tokens.json"
            sessions.touch(mode=0o600)
            sessions.write_text(json.dumps(tokens), encoding="utf-8")
            for users in STAGES:
                print(f"Running the {users}-student read stage.", flush=True)
                subprocess.run([
                    "docker", "run", "--rm", "--user", f"{os.getuid()}:{os.getgid()}",
                    "-v", f"{sessions}:/qa/tokens.json:ro",
                    "-v", f"{ROOT / 'deploy/aws/blue-green'}:/tests:ro",
                    "-e", f"STUDENT_VUS={users}", "grafana/k6:0.54.0", "run", "/tests/staging-student-load.js",
                ], check=True, timeout=125)
    finally:
        failures = 0
        for uid in created:
            try:
                api(auth + "/admin/users/" + uid, admin, "Remove staging load identity", method="DELETE", statuses=(200, 204))
            except RuntimeError:
                failures += 1
        print(f"Removed {len(created) - failures} of {len(created)} disposable staging identities.", flush=True)
        if created:
            remove_student_profiles(run, created)
        if failures:
            raise RuntimeError("One or more disposable staging identities could not be removed")


if __name__ == "__main__":
    try:
        main()
    except (RuntimeError, subprocess.SubprocessError) as error:
        raise SystemExit(str(error)) from None
