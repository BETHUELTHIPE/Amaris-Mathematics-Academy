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
import base64
from django.conf import settings
from django.core.files.base import ContentFile
from django.core.files.storage import storages
from django.utils import timezone
from content.models import VideoRequest
from content.services.payments import _payfast_mode

action, run, *args = sys.argv[1:]
assert re.fullmatch(r"[0-9]+-[0-9]+", run)
assert settings.SUPABASE_PROJECT_REF == "atyhhjwwxgzeurnwayay"
assert _payfast_mode() == "sandbox"
storage = storages["student_private"]
assert getattr(storage, "querystring_auth", False)
host = urlsplit(storage.endpoint_url).hostname
assert host and (host == "atyhhjwwxgzeurnwayay.supabase.co" or host.startswith("atyhhjwwxgzeurnwayay.storage.supabase."))
email = "bethuelmoukangwe8+amaris-video-qa-" + run + "@gmail.com"
topic = "AWS staging synthetic video " + run
query = VideoRequest.objects.filter(student__email=email, topic=topic)
key = "video-requests/staging-qa/" + run + ".mp4"
if action == "fulfil":
    item = query.get(reference=args[0])
    assert item.gateway_verified_at and item.paid_at and item.invoice_number and item.ticket_number
    assert item.status == VideoRequest.Status.QUEUED and item.confirmation_sent_at and not item.assigned_tutor_id
    data = base64.urlsafe_b64decode(args[1] + "=" * (-len(args[1]) % 4))
    assert data[4:8] == b"ftyp" and len(data) < 15000
    assert not storage.exists(key)
    assert storage.save(key, ContentFile(data)) == key
    item.status = VideoRequest.Status.READY
    item.video_provider = VideoRequest.VideoProvider.DIRECT
    item.video_external_id = key
    item.video_ready_at = timezone.now()
    item.full_clean()
    item.save(update_fields=("status", "video_provider", "video_external_id", "video_ready_at", "updated_at"))
    print("PASS: simulated staff release of the verification-paid fixture into private storage.")
elif action == "state":
    item = query.get(reference=args[0])
    print("QA_READY_MAIL:" + ("sent" if item.ready_notification_sent_at else "pending"))
elif action == "cleanup":
    items = list(query)
    for item in items:
        assert item.video_external_id in ("", key)
        docs = list(item.documents.all())
        item.status = VideoRequest.Status.CANCELLED
        item.video_external_id = ""
        item.save(update_fields=("status", "video_external_id", "updated_at"))
        for doc in docs:
            assert doc.storage_path.startswith(f"{item.student.supabase_user_id}/video-requests/{item.pk}/documents/"), "Unexpected document storage namespace"
            storage.delete(doc.storage_path)
            assert not storage.exists(doc.storage_path)
            doc.delete()
    if storage.exists(key):
        storage.delete(key)
    assert not storage.exists(key)
    print("PASS: retired the exact sandbox workflow and removed its document and MP4 objects.")
else:
    raise ValueError("Unsupported staging fixture operation.")
PY
