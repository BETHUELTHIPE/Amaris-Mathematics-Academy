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
from django.contrib import admin
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core import checks
from django.db import connection, transaction
from django.db.migrations.executor import MigrationExecutor
from django.test import Client
from django.urls import reverse
from amaris_cms.monitoring_status import monitor_statuses

assert os.environ["RELEASE_GIT_SHA"] == "250bb8e158962e81795b2e1177effa535037a6eb"
assert settings.SUPABASE_PROJECT_REF == "atyhhjwwxgzeurnwayay" and connection.vendor == "postgresql"
executor = MigrationExecutor(connection)
assert not executor.migration_plan(executor.loader.graph.leaf_nodes())
print("PASS: the exact Django image uses the staging Supabase database and has no pending migrations.")
print("Django deployment check IDs: " + (", ".join(sorted({m.id for m in checks.run_checks(include_deployment_checks=True)})) or "none"))
print("Registered admin models: " + ", ".join(sorted(model._meta.label for model in admin.site._registry)))
print("Runtime configuration: " + str({
    "debug": settings.DEBUG,
    "paystack_enabled": bool(getattr(settings, "PAYSTACK_ENABLED", False)),
    "s3_course_media": bool(getattr(settings, "ACADEMY_MEDIA_BUCKET", "")),
    "smtp_configured": bool(getattr(settings, "EMAIL_HOST_USER", "") and getattr(settings, "EMAIL_HOST_PASSWORD", "")),
    "monitoring_enabled": settings.MONITORING_CONSOLE_ENABLED,
}))
with transaction.atomic():
    try:
        def status(client, view, *args):
            path = reverse(view, args=args)
            return client.get(path, secure=True, HTTP_HOST="16.171.164.5").status_code

        anonymous = Client(raise_request_exception=False)
        assert status(anonymous, "admin:index") == 302
        assert status(anonymous, "admin:login") == 200
        print("PASS: anonymous index redirects to the working admin login.")
        auth = get_user_model().objects
        prefix = "admin-audit-" + uuid4().hex[:14]
        for role, group in (
            ("superuser", None),
            ("publisher", "Academy Content Publishers"),
            ("billing", "Academy Booking and Billing Reviewers"),
            ("student", None),
        ):
            user = auth.create_user(username=f"{prefix}-{role}", is_staff=role != "student", is_superuser=role == "superuser")
            if group:
                user.groups.add(Group.objects.get(name=group))
            client = Client(raise_request_exception=False)
            client.force_login(user)
            for tool, view in (
                ("index", "admin:index"),
                ("monitoring", "admin:amaris_monitoring_home"),
                ("pages", "admin:content_page_changelist"),
                ("courses", "admin:content_course_changelist"),
                ("bookings", "admin:content_liveclassbooking_changelist"),
                ("payments", "admin:content_payment_changelist"),
                ("invoices", "admin:content_invoice_changelist"),
                ("email outbox", "admin:content_notificationoutbox_changelist"),
                ("library", "admin:content_libraryresource_changelist"),
                ("video assets", "admin:content_videoasset_changelist"),
                ("tutor applications", "admin:content_tutorapplication_changelist"),
            ):
                print(f"ADMIN {role} | {tool} | {status(client, view)}")
            for tool in ("grafana", "prometheus", "flower"):
                print(f"MONITOR {role} | {tool} | {status(client, 'admin:amaris_monitoring_console', tool)}")
        for row in monitor_statuses():
            print(f"MONITOR STATUS {row['name']} | {row['status']}")
    finally:
        transaction.set_rollback(True)
print("PASS: synthetic Django users and sessions were rolled back.")
PY
