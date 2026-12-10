import assert from "node:assert/strict";
import test from "node:test";
import { fetchPublishedCms } from "../lib/published-cms-cache.ts";

test("coalesces anonymous requests, respects privacy and expiry, and does not cache errors", async (t) => {
  let calls = 0;
  let policy = "public, max-age=60";
  let status = 200;
  t.mock.method(globalThis, "fetch", async (_url, options) => {
    calls++;
    assert.equal(options.credentials, "omit");
    assert.deepEqual(options.headers, { Accept: "application/json" });
    await new Promise((resolve) => setTimeout(resolve, 5));
    return new Response(JSON.stringify({ calls }), { status, headers: {
      "content-type": "application/json", "cache-control": policy,
    } });
  });
  const base = "http://fixture.test";
  const now = Date.now();
  const clock = t.mock.method(Date, "now", () => now);
  const batch = await Promise.all(Array.from({ length: 12 }, () => fetchPublishedCms(base, "/bootstrap/")));
  assert.equal(calls, 1);
  assert(batch.every((v) => v.calls === 1));
  await fetchPublishedCms(base, "/bootstrap/");
  assert.equal(calls, 1);
  clock.mock.mockImplementation(() => now + 15_001);
  assert.equal((await fetchPublishedCms(base, "/bootstrap/")).calls, 2);
  policy = "private, no-store";
  for (let i = 0; i < 2; i++) await fetchPublishedCms(base, "/courses/plain/");
  assert.equal(calls, 4);
  assert.equal(await fetchPublishedCms(base, "/student/orders/"), null);
  assert.equal(calls, 4);
  status = 404;
  assert.equal(await fetchPublishedCms(base, "/courses/unpublished/"), undefined);
  status = 503;
  assert.equal(await fetchPublishedCms(base, "/courses/failure/"), null);
  status = 200;
  assert.equal((await fetchPublishedCms(base, "/courses/failure/")).calls, 7);
});
