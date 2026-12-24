"""Read-only check of the academy Vimeo token. Prints no secret and uploads nothing."""

import json
import os
import re
import sys
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

NEEDED = {"private", "upload", "edit"}
SOURCE = Path(__file__).parents[2] / "backend/content/services/course_media.py"
FOLDER = re.search(r'^FOLDER = "(/users/\d+/projects/\d+)"$', SOURCE.read_text(), re.M).group(1)


def get(path, token):
    request = Request(
        f"https://api.vimeo.com{path}",
        headers={"Authorization": f"Bearer {token}", "Accept": "application/vnd.vimeo.*+json;version=3.4"},
    )
    try:
        with urlopen(request, timeout=20) as response:
            return response.status, json.load(response)
    except HTTPError as exc:
        return exc.code, {}


def main():
    token = os.environ.get("ACADEMY_VIMEO_TOKEN", "").strip()
    if not token:
        print("MISSING: the staging secret ACADEMY_VIMEO_TOKEN is not saved.")
        return 1
    status, verified = get("/oauth/verify", token)
    if status != 200:
        print(f"REJECTED: Vimeo does not accept the token (HTTP {status}).")
        return 1
    problems = []
    missing = NEEDED - set((verified.get("scope") or "").split())
    if missing:
        problems.append(f"the token lacks these scopes: {', '.join(sorted(missing))}")
    owner = FOLDER.split("/projects/")[0]
    status, me = get("/me?fields=uri,account", token)
    if status != 200 or me.get("uri") != owner:
        problems.append("the token does not belong to the Vimeo account that holds the academy folder")
    else:
        print("Vimeo plan:", me.get("account"))
    if get(f"{FOLDER}?fields=uri", token)[0] != 200:
        problems.append("the token cannot open the academy folder")
    for problem in problems:
        print("PROBLEM:", problem)
    if not problems:
        print("OK: token, scopes, account and folder. Upload approval is only proved by a real upload.")
    return bool(problems)


if __name__ == "__main__":
    sys.exit(main())
