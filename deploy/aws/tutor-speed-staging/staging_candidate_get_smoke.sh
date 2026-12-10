#!/bin/bash
set -euo pipefail
[[ "${1:-}" =~ ^[a-f0-9]{32}$ && "${2:-}" =~ ^[a-f0-9]{40}$ && "${3:-}" =~ ^sha256:[a-f0-9]{64}$ ]]
task="arn:aws:ecs:eu-north-1:110156539003:task/amaris-ecs-staging/$1"
container="$(docker ps -q --filter "label=com.amazonaws.ecs.task-arn=$task" --filter label=com.amazonaws.ecs.container-name=frontend)"
[[ "$container" =~ ^[a-f0-9]{12,64}$ ]]
test "$(docker inspect --format '{{.Config.Image}}' "$container")" = "110156539003.dkr.ecr.eu-north-1.amazonaws.com/amaris-staging-frontend@$3"
test "$(docker inspect --format '{{index .Config.Labels "org.opencontainers.image.revision"}}' "$container")" = "$2"
timeout --kill-after=2 18 docker exec -i "$container" node --input-type=module - <<'JS'
import assert from 'node:assert/strict';
const headers = { host: '16.171.164.5', 'x-forwarded-proto': 'https' };
const get = (path) => fetch('http://127.0.0.1:3000' + path, {headers, redirect: 'manual', signal: AbortSignal.timeout(2300)});
const ready = await get('/health/ready');
assert.equal(ready.status, 200);
assert.equal((await ready.json()).service, 'amaris-student-frontend');
const login = await get('/login');
assert.equal(login.status, 200);
await login.body.cancel();
for (const path of ["/dashboard","/dashboard/account","/tutor/dashboard","/tutor/dashboard/library","/tutor/dashboard/personnel","/tutor/dashboard/videos"]) {
  const tutor = path.startsWith("/tutor/");
  const res = await get(path);
  const cache = res.headers.get('cache-control') || '';
  assert.match(cache, /\bprivate\b/);
  assert.match(cache, /\bno-store\b/);
  if ([302,303,307,308].includes(res.status)) {
    const location = new URL(res.headers.get('location'), 'https://16.171.164.5');
    assert.equal(location.origin, 'https://16.171.164.5');
    assert.equal(location.pathname, tutor ? '/tutor/login' : '/login');
    if (!tutor) assert.equal(location.searchParams.get('next'), path);
    await res.body.cancel();
  } else {
    assert.equal(res.status, 200);
    const body = await res.text();
    assert.ok(body.includes(tutor ? '/tutor/login' : '/login?next='));
    assert.ok(!body.includes('Student bookings'));
    assert.ok(!body.includes('Cell phone number'));
  }
}
console.log('PASS_STAGING_CANDIDATE_GETS');
JS
