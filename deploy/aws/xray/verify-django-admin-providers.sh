#!/usr/bin/env bash
set -euo pipefail
[[ "$1" =~ ^[a-f0-9]{32}$ ]]
backend="$(docker ps -q --filter "label=com.amazonaws.ecs.task-arn=arn:aws:ecs:eu-north-1:110156539003:task/amaris-ecs-staging/$1" --filter label=com.amazonaws.ecs.container-name=backend)"
[[ "$backend" =~ ^[a-f0-9]{12,64}$ ]]
docker exec -i "$backend" python - <<'PY'
import os
from pathlib import Path
from uuid import uuid4

for entry in Path("/proc/1/environ").read_bytes().split(b"\0"):
    if entry:
        name, _, value = os.fsdecode(entry).partition("=")
        os.environ[name] = value
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "amaris_cms.settings")

import django
django.setup()
from django.conf import settings
from django.core.mail import get_connection
from content.services.course_media import FOLDER, _vimeo, enabled_providers, s3_client

assert os.environ["RELEASE_GIT_SHA"] == "250bb8e158962e81795b2e1177effa535037a6eb"
assert settings.SUPABASE_PROJECT_REF == "atyhhjwwxgzeurnwayay"
providers = enabled_providers()
print(f"Video upload providers: S3={providers['s3']}, Vimeo={providers['vimeo']}")
if providers["s3"]:
    try:
        client = s3_client()
        url = client.generate_presigned_url(
            "get_object",
            Params={"Bucket": settings.ACADEMY_MEDIA_BUCKET, "Key": "academy-media/admin-readiness-unwritten-probe"},
            ExpiresIn=60,
        )
        from urllib.parse import urlsplit
        assert urlsplit(url).hostname == f"{settings.ACADEMY_MEDIA_BUCKET}.s3.{settings.ACADEMY_MEDIA_REGION}.amazonaws.com"
        print("S3: ECS credentials generated a regional signed URL.")
    except Exception as error:
        print(f"S3 signing failed: {type(error).__name__}")
if providers["vimeo"]:
    try:
        assert _vimeo(FOLDER + "?fields=uri").get("uri") == FOLDER
        print("Vimeo: the configured token can read the expected video folder.")
    except Exception as error:
        print(f"Vimeo folder validation failed: {type(error).__name__}, HTTP {getattr(error, 'code', 'unknown')}")
if settings.EMAIL_BACKEND == "django.core.mail.backends.smtp.EmailBackend":
    mail = get_connection(timeout=6, fail_silently=False)
    try:
        assert settings.EMAIL_HOST_USER and settings.EMAIL_HOST_PASSWORD and (settings.EMAIL_USE_TLS or settings.EMAIL_USE_SSL)
        assert mail.open()
        print("Email: SMTP TLS authentication passed. No message was sent.")
    except Exception as error:
        print(f"Email SMTP validation failed: {type(error).__name__}, SMTP {getattr(error, 'smtp_code', 'unknown')}")
    finally:
        mail.close()
else:
    print("Email: runtime uses a different mail transport.")
PY
