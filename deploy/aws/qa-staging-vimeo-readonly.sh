#!/usr/bin/env bash
set -euo pipefail
task="$1"
[[ "$task" =~ ^[a-f0-9]{32}$ ]]
container="$(docker ps -q --filter "label=com.amazonaws.ecs.task-arn=arn:aws:ecs:eu-north-1:110156539003:task/amaris-ecs-staging/$task" --filter label=com.amazonaws.ecs.container-name=backend)"
[[ "$container" =~ ^[a-f0-9]{12,64}$ ]]
docker exec -i "$container" python - <<'PY'
import os
from pathlib import Path
from urllib.error import HTTPError, URLError
for entry in Path("/proc/1/environ").read_bytes().split(b"\0"):
    if entry:
        key, _, value=os.fsdecode(entry).partition("=")
        os.environ[key]=value
import django
os.environ.setdefault("DJANGO_SETTINGS_MODULE","amaris_cms.settings")
django.setup()
from django.conf import settings
from content.services.course_media import FOLDER, _vimeo, enabled_providers
assert settings.SUPABASE_PROJECT_REF=="atyhhjwwxgzeurnwayay"
if not enabled_providers()["vimeo"]:
    print("BLOCKED: Vimeo is not enabled on this exact staging app (upload token and embed-domain allowlist are required). No provider request was sent.")
else:
    print("Staging shows Vimeo configured; testing only read access to the existing course folder.")
    try:
        payload=_vimeo(FOLDER+"?fields=uri")
        assert payload.get("uri")==FOLDER
    except HTTPError as error:
        print(f"BLOCKED: Vimeo course folder preflight returned HTTP {error.code}. No video was created or uploaded.")
    except (URLError, TimeoutError, AssertionError) as error:
        print(f"BLOCKED: Vimeo course folder read could not be verified ({type(error).__name__}). No video was created or uploaded.")
    else:
        print("PASS: the configured staging token read the selected Vimeo course folder. Upload permission, allowance and private player remain unverified; no video created or uploaded.")
PY
