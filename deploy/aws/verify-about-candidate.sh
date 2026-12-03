#!/usr/bin/env bash
set -euo pipefail
[[ "$1" =~ ^[a-f0-9]{32}$ ]]
frontend="$(docker ps -q --filter "label=com.amazonaws.ecs.task-arn=arn:aws:ecs:eu-north-1:110156539003:task/amaris-ecs-staging/$1" \
  --filter label=com.amazonaws.ecs.container-name=frontend)"
[[ "$frontend" =~ ^[a-f0-9]{12,64}$ ]]
docker exec -i "$frontend" node --input-type=module - <<'JS'
import assert from "node:assert/strict";

const origin = "http://127.0.0.1:3000";
const options = { headers: { Host: "16.171.164.5", "X-Forwarded-Proto": "https" }, signal: AbortSignal.timeout(10000) };
const about = await fetch(origin + "/about", options);
assert.equal(about.status, 200);
const html = await about.text();
assert(html.includes("Bachelor of Science (BSc) in Physics"));
assert(html.includes("2007 · Partially completed"));
assert(/<img\b[^>]*\bsrc="\/founder-bethuel-moukangwe\.jpg"/.test(html));
const response = await fetch(origin + "/founder-bethuel-moukangwe.jpg", { ...options, redirect: "error" });
assert.equal(response.status, 200);
assert.match(response.headers.get("content-type"), /^image\/jpeg\b/);
const image = new Uint8Array(await response.arrayBuffer());
assert(image.length > 10000 && image[0] === 255 && image[1] === 216 && image[2] === 255);
console.log("PASS: the candidate frontend serves the exact Physics title and the founder portrait.");
JS
