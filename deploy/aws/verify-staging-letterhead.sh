#!/usr/bin/env bash
set -euo pipefail

task="arn:aws:ecs:eu-north-1:110156539003:task/amaris-ecs-staging/$1"
payment="$2"
working="$3"
[[ "$payment" =~ ^[a-f0-9]{64}$ && "$working" =~ ^[a-f0-9]{64}$ ]]
frontend="$(docker ps -q --filter "label=com.amazonaws.ecs.task-arn=$task" --filter label=com.amazonaws.ecs.container-name=frontend)"
backend="$(docker ps -q --filter "label=com.amazonaws.ecs.task-arn=$task" --filter label=com.amazonaws.ecs.container-name=backend)"
[[ "$frontend" =~ ^[a-f0-9]{12,64}$ && "$backend" =~ ^[a-f0-9]{12,64}$ ]]

docker exec "$frontend" node -e '
const { createHash } = require("node:crypto");
const assert = require("node:assert/strict");
(async () => {
  for (const [name, digest] of [["payment", process.argv[1]], ["working", process.argv[2]]]) {
    const response = await fetch(`http://127.0.0.1:3000/policies/${name}-policy.pdf`, {signal: AbortSignal.timeout(8000)});
    assert.equal(response.status, 200);
    const pdf = Buffer.from(await response.arrayBuffer());
    assert.equal(createHash("sha256").update(pdf).digest("hex"), digest);
    console.log(`PASS: the exact branded ${name} policy PDF is served by this replica.`);
  }
})().catch(error => { console.error(error.name); process.exitCode = 1; });' "$payment" "$working"

docker exec -i "$backend" python - <<'PY'
import os
from pathlib import Path
from urllib.parse import urlsplit

for entry in Path("/proc/1/environ").read_bytes().split(b"\0"):
    if b"=" in entry:
        key, value = entry.split(b"=", 1)
        os.environ[os.fsdecode(key)] = os.fsdecode(value)
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "amaris_cms.settings")
import django
django.setup()
from django.conf import settings
from html.parser import HTMLParser
from content.services.official_letterhead import official_letterhead_email
from content.services.pdf_letterhead import pdf_letterhead

assert settings.SUPABASE_PROJECT_REF == "atyhhjwwxgzeurnwayay"
message = official_letterhead_email(subject="Staging fixture", heading="Staging fixture", to=[],
                                   body_lines=["Letterhead check"], reference="LETTERHEAD-STAGING")
html, mime = message.alternatives[0]
assert mime == "text/html"
for part in (message.body, html):
    assert "Amaris Mathematics Academy" in part and "LETTERHEAD-STAGING" in part

class Logos(HTMLParser):
    found = False
    def handle_starttag(self, tag, attrs):
        if tag == "img":
            src = urlsplit(dict(attrs).get("src", ""))
            self.found |= src.scheme == "https" and src.path.endswith("/amaris-academy-icon-192.png")

logo = Logos()
logo.feed(html)
assert logo.found and callable(pdf_letterhead)
print("PASS: staging generated both email formats with the company letterhead and the HTML logo. No SMTP call was made.")
PY
