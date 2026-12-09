#!/usr/bin/env bash
set -euo pipefail
[[ "$1" =~ ^[a-f0-9]{32}$ && "$2" =~ ^(migrate|paused|online)$ ]]
task="arn:aws:ecs:eu-north-1:110156539003:task/amaris-ecs-staging/$1"
backend="$(docker ps -q --filter "label=com.amazonaws.ecs.task-arn=$task" --filter label=com.amazonaws.ecs.container-name=backend)"
[[ "$backend" =~ ^[a-f0-9]{12,64}$ ]]
docker exec -i "$backend" python - "$2" <<'PYTHON'
import os
from pathlib import Path
import sys

for field in Path("/proc/1/environ").read_bytes().split(b"\0"):
    if b"=" in field:
        k, v = field.split(b"=", 1)
        os.environ[os.fsdecode(k)] = os.fsdecode(v)
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "amaris_cms.settings")
import django
django.setup()
from django.conf import settings
from django.db import connection, transaction
from django.db.migrations.executor import MigrationExecutor
from django.test import Client
from content.management.commands.seed_aws_staging_site_settings import require_staging_database

require_staging_database()
assert not settings.TUTOR_MANUAL_EFT_RECORDING_ENABLED, "Never record live EFTs on staging."
target = ("content", "0032_tutor_manual_eft_audit")
mode = sys.argv[1]

def assert_not_public(cursor):
    cursor.execute("""
        SELECT relrowsecurity,
               has_table_privilege('anon', c.oid, 'SELECT,INSERT,UPDATE,DELETE'),
               has_table_privilege('authenticated', c.oid, 'SELECT,INSERT,UPDATE,DELETE')
        FROM pg_class c WHERE c.oid = 'public.content_tutorpayout'::regclass
    """)
    rls, anon, authenticated = cursor.fetchone()
    assert rls and not anon and not authenticated, "Finance table needs existing Data API protection before deployment."

if mode == "migrate":
    with transaction.atomic():
        with connection.cursor() as cursor:
            cursor.execute("SET LOCAL lock_timeout = '3s'")
            cursor.execute("SET LOCAL statement_timeout = '30s'")
            cursor.execute("SELECT pg_try_advisory_xact_lock(7395020310248191)")
            assert cursor.fetchone() == (True,), "Another staging payout migration is active."
            assert_not_public(cursor)
        executor = MigrationExecutor(connection)
        executor.loader.check_consistent_history(connection)
        plan = [(m.app_label, m.name, backward) for m, backward in executor.migration_plan(executor.loader.graph.leaf_nodes())]
        assert plan in ([], [(*target, False)]), "Unexpected staging database migration history."
        if plan:
            executor.migrate([target])
        with connection.cursor() as cursor:
            assert_not_public(cursor)
assert target in MigrationExecutor(connection).loader.applied_migrations
request = {"secure": True, "HTTP_HOST": "16.171.164.5"}
client = Client()
assert client.get("/api/v1/tutor/earnings/", **request).status_code in {401, 403}
assert client.get("/admin/content/tutorpayout/", **request).status_code == 302
print("PASS: staging ledger, payout privacy and tenant guard verified; no settlement was recorded.")
PYTHON

if [[ "$2" != migrate ]]; then
  frontend="$(docker ps -q --filter "label=com.amazonaws.ecs.task-arn=$task" --filter label=com.amazonaws.ecs.container-name=frontend)"
  [[ "$frontend" =~ ^[a-f0-9]{12,64}$ ]]
  docker exec -i "$frontend" node - <<'NODE'
const assert = require("node:assert/strict");
const origin = "http://127.0.0.1:3000";
(async () => {
  const page = await fetch(origin, {signal:AbortSignal.timeout(15000)});
  assert.equal(page.status, 200);
  const header = (await page.text()).match(/<header\b[^>]*>[\s\S]*?<\/header>/)?.[0];
  const logo = header?.match(/<img\b[^>]*class="[^"]*sm:size-14[^"]*"[^>]*>/)?.[0]?.match(/\ssrc="([^"]+)"/)?.[1]?.replaceAll("&amp;", "&");
  assert(logo, "The current responsive logo must remain visible.");
  const image = await fetch(new URL(logo, origin), {signal:AbortSignal.timeout(10000)});
  assert(image.ok && image.headers.get("content-type")?.startsWith("image/"));
  const tutor = await fetch(origin + "/tutor/dashboard?tab=earnings", {redirect:"manual", signal:AbortSignal.timeout(15000)});
  assert(tutor.status === 200 || tutor.status === 307 || tutor.status === 308);
  if (tutor.status === 200) assert((await tutor.text()).includes("/tutor/login"));
  else assert(tutor.headers.get("location")?.includes("/tutor/login"));
  console.log("PASS: responsive logo remained visible and anonymous tutor dashboard access is denied.");
})().catch(err => { console.error(err.name + ": " + err.message); process.exitCode=1; });
NODE
fi
