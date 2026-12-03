#!/usr/bin/env bash
set -euo pipefail
[[ "$1" =~ ^[a-f0-9]{32}$ && "$2" =~ ^(online|paused)$ ]]
backend="$(docker ps -q --filter "label=com.amazonaws.ecs.task-arn=arn:aws:ecs:eu-north-1:110156539003:task/amaris-ecs-staging/$1" \
  --filter label=com.amazonaws.ecs.container-name=backend)"
[[ "$backend" =~ ^[a-f0-9]{12,64}$ ]]
docker exec -i "$backend" python - "$2" <<'PYTHON'
import json
import os
from pathlib import Path
from secrets import token_urlsafe
import sys
import time

for field in Path("/proc/1/environ").read_bytes().split(b"\0"):
    if b"=" in field:
        key, value = field.split(b"=", 1)
        os.environ[os.fsdecode(key)] = os.fsdecode(value)
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "amaris_cms.settings")

import django
django.setup()
from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import transaction
from django.test import Client
from django.urls import reverse
from amaris_cms.monitoring_status import _probe

assert settings.MONITORING_CONSOLE_ENABLED and settings.MONITORING_FLOWER_BASIC_AUTH
assert all(getattr(settings, "MONITORING_" + name + "_URL").startswith("http://10.86.0.202:")
           for name in ("GRAFANA", "PROMETHEUS", "FLOWER"))
host = "16.171.164.5"
base = "/admin/monitoring/"
origin = "https://" + host
request = {"secure": True, "HTTP_HOST": host}
assert Client().get(base, **request).status_code == 302

with transaction.atomic():
    try:
        manager = get_user_model().objects
        user = manager.create_user(username="console-audit-" + token_urlsafe(14), password=token_urlsafe(32),
                                   is_staff=True, is_superuser=True)
        staff = manager.create_user(username="console-staff-" + token_urlsafe(14), is_staff=True)
        ordinary = Client()
        ordinary.force_login(staff)
        assert ordinary.get(base, **request).status_code == 403
        assert ordinary.get(base + "grafana/", **request).status_code == 403
        admin = Client(enforce_csrf_checks=True)
        admin.force_login(user)
        for _ in range(8):
            _probe.cache_clear()
            overview = admin.get(base, **request)
            assert overview.status_code == 200
            seen = {row["name"]: row["status"] for row in overview.context_data["monitoring_services"]}
            if seen.get("grafana") == seen.get("prometheus") == "reachable":
                if seen.get("flower") == "reachable" or sys.argv[1] == "paused" and seen.get("flower") == "degraded":
                    break
            time.sleep(3)
        else:
            raise AssertionError("Not all three private tools are usable: " + repr(seen))
        data = admin.get(base + "prometheus/api/v1/query", {"query": 'up{job="django"}'}, **request)
        assert data.status_code == 200 and any(item["value"][1] == "1" for item in data.json()["data"]["result"])
        grafana = admin.get(base + "grafana/api/dashboards/uid/amaris-staging-operations", **request)
        assert grafana.status_code == 200 and grafana.json()["dashboard"]["uid"] == "amaris-staging-operations"
        query = {"from":"now-5m","to":"now","queries":[{"refId":"A","datasource":{"uid":"amaris-prometheus"},
                "expr": 'up{job="django"}', "instant": True}]}
        route = base + "grafana/api/ds/query"
        frames = admin.post(route, data=json.dumps(query), content_type="application/json", HTTP_ORIGIN=origin, **request)
        assert frames.status_code == 200 and frames.json()["results"]["A"]["frames"]
        flower = admin.get(base + "flower/api/workers?status=true", **request)
        assert flower.status_code == 200 and isinstance(flower.json(), dict)
        if sys.argv[1] == "online":
            assert any(status is True for status in flower.json().values())
        assert admin.post(base + "flower/api/worker/shutdown/synthetic", **request).status_code in {403, 405}
    finally:
        transaction.set_rollback(True)
print("PASS: admin accessed Grafana, Prometheus and Flower through Django. Non-superusers were denied.")
PYTHON

