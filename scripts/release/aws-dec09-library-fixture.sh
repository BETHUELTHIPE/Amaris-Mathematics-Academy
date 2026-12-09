#!/usr/bin/env bash
set -euo pipefail
backend="$(docker ps -q --filter label=com.amazonaws.ecs.container-name=backend --filter label=com.amazonaws.ecs.task-definition-family=amaris-ecs-staging-alb-web)"
[[ "$backend" =~ ^[a-f0-9]{12,64}$ ]]
docker exec -i "$backend" python - "$@" <<'PY'
import os
import re
import sys
from pathlib import Path
from urllib.parse import urlsplit
from uuid import UUID

for pair in Path("/proc/1/environ").read_bytes().split(b"\0"):
    if b"=" in pair:
        name, value = pair.split(b"=", 1)
        os.environ[os.fsdecode(name)] = os.fsdecode(value)
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "amaris_cms.settings")
import django
django.setup()
from django.conf import settings
from django.core.files.base import ContentFile
from content.library_models import LibraryResource
from content.services.payments import _payfast_mode

action, run, resource_id = sys.argv[1:]
rid = UUID(resource_id)
assert re.fullmatch(r"[0-9]+-[0-9]+", run)
assert settings.SUPABASE_PROJECT_REF == "atyhhjwwxgzeurnwayay"
assert _payfast_mode() == "sandbox"
storage = LibraryResource._meta.get_field("file").storage
assert getattr(storage, "querystring_auth", False), "Expected private staging Library storage"
host = urlsplit(storage.endpoint_url).hostname
assert host and (host == "atyhhjwwxgzeurnwayay.supabase.co" or host.startswith("atyhhjwwxgzeurnwayay.storage.supabase.")), "Not the staging storage project"
title = "AWS staging synthetic student Library " + run
query = LibraryResource.objects.filter(pk=rid, title=title)
if action == "prepare":
    obj = LibraryResource(id=rid, title=title, description="Synthetic worksheet for an isolated release test.",
                          resource_type="worksheet", subject="Mathematics", level="QA",
                          sharing_permitted=True, is_published=False)
    obj.file = ContentFile(("AWS staging synthetic worksheet " + run + "\n").encode(), name="staging-qa.txt")
    try:
        obj.save(force_insert=True)
    except Exception:
        if obj.file._committed and re.fullmatch(r"library/[0-9a-f]{32}\.txt", obj.file.name):
            storage.delete(obj.file.name)
        raise
    print("PASS: synthetic worksheet staged privately and unpublished.")
elif action == "publish":
    assert query.update(is_published=True) == 1
    print("PASS: published the exact synthetic worksheet.")
elif action == "cleanup":
    obj = query.first()
    if obj is not None:
        query.update(is_published=False)
        assert re.fullmatch(r"library/[0-9a-f]{32}\.txt", obj.file.name)
        storage.delete(obj.file.name)
        assert not storage.exists(obj.file.name)
        query.delete()
    print("PASS: removed the exact synthetic worksheet and its storage object.")
else:
    raise ValueError("Unsupported staging fixture operation.")
PY
