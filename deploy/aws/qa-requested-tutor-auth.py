"""Give the AWS staging browser a disposable verified Supabase identity."""

import json
import os
import re
import secrets
import sys
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen


PROJECT = "atyhhjwwxgzeurnwayay"
AUTH = f"https://{PROJECT}.supabase.co/auth/v1"


def api(url, headers, operation, *, method="GET", payload=None, statuses=(200,)):
    data = None if payload is None else json.dumps(payload).encode()
    request = Request(url, data=data, method=method, headers={"Content-Type": "application/json", **headers})
    try:
        with urlopen(request, timeout=20) as response:
            if response.status not in statuses:
                raise RuntimeError(f"{operation}: unexpected HTTP {response.status}")
            body = response.read()
            return json.loads(body) if body else None
    except HTTPError as error:
        raise RuntimeError(f"{operation}: HTTP {error.code}") from None


def main(mode):
    run = f"{os.environ['GITHUB_RUN_ID']}-{os.environ['GITHUB_RUN_ATTEMPT']}"
    if not re.fullmatch(r"[0-9]+-[0-9]+", run):
        raise RuntimeError("Invalid GitHub acceptance run identifier")
    actor = os.environ["QA_ACTOR"]
    if actor not in {"owner", "other", "tutor"}:
        raise RuntimeError("Unexpected fixture role")
    prefix = actor.upper()
    email = f"qa-student-{actor}-{run}@example.test"
    keys = api(f"https://api.supabase.com/v1/projects/{PROJECT}/api-keys?reveal=true",
               {"Authorization": "Bearer " + os.environ["SUPABASE_ACCESS_TOKEN"]}, "Read staging Auth key")
    key = next((row["api_key"] for row in keys if row.get("name") == "service_role"
                and row.get("api_key", "").startswith("eyJ")), None)
    if not key:
        raise RuntimeError("The staging Auth administrator key is unavailable")
    admin = {"apikey": key, "Authorization": "Bearer " + key}
    if mode == "create":
        public = os.environ["QA_PUBLIC_KEY"]
        if not public:
            raise RuntimeError("The staging publishable key is unavailable")
        password = secrets.token_urlsafe(44) + "!9aA"
        user = api(AUTH + "/admin/users", admin, "Create disposable staging student", method="POST", statuses=(200, 201),
                   payload={"email": email, "password": password, "email_confirm": True, "user_metadata": {
                       "first_name": "Acceptance", "last_name": "Student", "amaris_browser_run": run,
                   }})
        user_id = user.get("id", "")
        if not re.fullmatch(r"[0-9a-f-]{36}", user_id) or user.get("email", "").lower() != email:
            raise RuntimeError("Staging Auth returned an unexpected disposable identity")
        for secret in (email, password):
            print(f"::add-mask::{secret}", flush=True)
        with Path(os.environ["GITHUB_ENV"]).open("a", encoding="utf-8") as environment:
            environment.write(f"{prefix}_QA_ID={user_id}\n{prefix}_QA_EMAIL={email}\n{prefix}_QA_PASSWORD={password}\n")
        session = api(AUTH + "/token?grant_type=password", {"apikey": public}, "Staging password grant", method="POST",
                      payload={"email": email, "password": password})
        if session["user"]["id"] != user_id or not session["user"].get("email_confirmed_at"):
            raise RuntimeError("The staging password grant returned an unexpected identity")
        print("PASS: a disposable verified staging student authenticated against Supabase.")
    else:
        user_id = os.environ[f"{prefix}_QA_ID"]
        if not re.fullmatch(r"[0-9a-f-]{36}", user_id):
            raise RuntimeError("Invalid browser acceptance user ID")
        path = AUTH + "/admin/users/" + user_id
        user = api(path, admin, "Read disposable staging student")
        if user.get("email", "").lower() != email or user.get("user_metadata", {}).get("amaris_browser_run") != run:
            raise RuntimeError("Cleanup identity does not match this acceptance run")
        api(path, admin, "Remove disposable staging student", method="DELETE", statuses=(200, 204))
        print("PASS: this run’s disposable Auth user was removed.")


if __name__ == "__main__":
    if len(sys.argv) != 2 or sys.argv[1] not in {"create", "cleanup"}:
        raise SystemExit("Usage: aws-student-browser-fixture.py create|cleanup")
    try:
        main(sys.argv[1])
    except RuntimeError as error:
        raise SystemExit(str(error)) from None
