import assert from "node:assert/strict";
import test from "node:test";
import { createVideoRequestPackageCache } from "../lib/video-request-package-cache.ts";

test("coalesces slow in-flight public pricing and reuses only fresh results", async () => {
  let hits = 0;
  let release;
  let clock = 0;
  const packages = [{ value: "chapter_topic", amount: "450.00" }];
  const get = createVideoRequestPackageCache(async () => {
    hits += 1;
    if (hits === 1) await new Promise((resolve) => { release = resolve; });
    return packages;
  }, 300_000, () => clock);

  const requests = Array.from({ length: 25 }, () => get("https://cms.example.test/packages/"));
  assert.equal(hits, 1);
  release();
  assert.deepEqual(await Promise.all(requests), Array(25).fill(packages));
  assert.deepEqual(await get("https://cms.example.test/packages/"), packages);
  assert.equal(hits, 1);
  clock = 300_000;
  await get("https://cms.example.test/packages/");
  assert.equal(hits, 2);
});

test("failures are not cached and different CMS URLs do not share a result", async () => {
  let hits = 0;
  const get = createVideoRequestPackageCache(async (url) => {
    hits += 1;
    return hits === 1 ? null : [url];
  }, 300_000);
  assert.equal(await get("https://a.example.test/packages/"), null);
  assert.deepEqual(await get("https://a.example.test/packages/"), ["https://a.example.test/packages/"]);
  assert.deepEqual(await get("https://b.example.test/packages/"), ["https://b.example.test/packages/"]);
  assert.equal(hits, 3);
});
