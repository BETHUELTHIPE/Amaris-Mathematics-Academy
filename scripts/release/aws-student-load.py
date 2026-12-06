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
    key = next(row["api_key"] for row in keys if row.get("name") == "service_role"
               and row.get("api_key", "").startswith("eyJ"))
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
        if failures:
            raise RuntimeError("One or more disposable staging identities could not be removed")


if __name__ == "__main__":
    try:
        main()
    except (RuntimeError, subprocess.SubprocessError) as error:
        raise SystemExit(str(error)) from None
