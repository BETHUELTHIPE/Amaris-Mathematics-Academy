#!/usr/bin/env bash
set -euo pipefail
[[ "$1" =~ ^[a-f0-9]{32}$ && "$2" =~ ^[a-f0-9]{40}$ ]]
backend="$(docker ps -q --filter "label=com.amazonaws.ecs.task-arn=arn:aws:ecs:eu-north-1:110156539003:task/amaris-ecs-staging/$1" --filter label=com.amazonaws.ecs.container-name=backend)"
[[ "$backend" =~ ^[a-f0-9]{12,64}$ ]]
docker exec -i "$backend" python - "$2" <<'PY'
import os
import secrets
import sys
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
from content.services.course_media import enabled_providers

assert os.environ["RELEASE_GIT_SHA"] == sys.argv[1]
assert settings.SUPABASE_PROJECT_REF == "atyhhjwwxgzeurnwayay" and connection.vendor == "postgresql"
executor = MigrationExecutor(connection)
assert not executor.migration_plan(executor.loader.graph.leaf_nodes())
print("PASS: the exact Django image uses the staging Supabase database and has no pending migrations.")
print("Django deployment check IDs: " + (", ".join(sorted({m.id for m in checks.run_checks(include_deployment_checks=True)})) or "none"))

print("Runtime configuration: " + str({
    "debug": settings.DEBUG,
    "paystack_enabled": bool(getattr(settings, "PAYSTACK_ENABLED", False)),
    "video_upload_providers": enabled_providers(),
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
        password = secrets.token_urlsafe(32)
        for role, group in (
            ("superuser", None),
            ("publisher", "Academy Content Publishers"),
            ("billing", "Academy Booking and Billing Reviewers"),
            ("student", None),
        ):
            user = auth.create_user(
                username=f"{prefix}-{role}", password=password if role == "superuser" else None,
                is_staff=role != "student", is_superuser=role == "superuser",
            )
            if group:
                user.groups.add(Group.objects.get(name=group))
            client = Client(raise_request_exception=False, enforce_csrf_checks=role == "superuser")
            if role == "superuser":
                login = reverse("admin:login")
                assert status(client, "admin:login") == 200
                reply = client.post(
                    login,
                    {"username": user.username, "password": password, "csrfmiddlewaretoken": client.cookies["csrftoken"].value},
                    secure=True,
                    HTTP_HOST="16.171.164.5",
                    HTTP_ORIGIN="https://16.171.164.5",
                )
                assert reply.status_code == 302 and "_auth_user_id" in client.session
                print("PASS: the real Django Admin login accepted the synthetic superuser with CSRF protection.")
            else:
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
            expected = {
                "publisher": {"index", "pages", "courses", "video assets"},
                "billing": {"index", "bookings", "payments", "invoices", "email outbox"},
            }
            if role == "superuser":
                monitored = client.get(reverse("admin:amaris_monitoring_home"), secure=True, HTTP_HOST="16.171.164.5")
                assert monitored.status_code == 200
                html = monitored.content.decode()
                for tag in ("ECS services", "CloudWatch logs", "CloudWatch alarms", "X-Ray traces"):
                    assert tag in html, tag
                assert "https://eu-north-1.console.aws.amazon.com/" in html
                assert "Render" not in html
                print("PASS: AWS operations links appear on the real superuser dashboard.")
                for model in admin.site._registry:
                    info = model._meta
                    view = f"admin:{info.app_label}_{info.model_name}_changelist"
                    assert status(client, view) == 200, info.label
                print(f"PASS: all {len(admin.site._registry)} registered Django Admin changelists opened.")
            elif role == "student":
                assert status(client, "admin:index") == 302
                assert status(client, "admin:amaris_monitoring_home") == 302
            else:
                for tool, view in (
                    ("pages", "admin:content_page_changelist"),
                    ("courses", "admin:content_course_changelist"),
                    ("bookings", "admin:content_liveclassbooking_changelist"),
                    ("payments", "admin:content_payment_changelist"),
                    ("invoices", "admin:content_invoice_changelist"),
                    ("email outbox", "admin:content_notificationoutbox_changelist"),
                    ("monitoring", "admin:amaris_monitoring_home"),
                ):
                    assert status(client, view) == (200 if tool in expected[role] else 403), (role, tool)
                print(f"PASS: {role} cannot open tools outside their role.")
    finally:
        transaction.set_rollback(True)
print("PASS: synthetic Django users and sessions were rolled back.")
PY
