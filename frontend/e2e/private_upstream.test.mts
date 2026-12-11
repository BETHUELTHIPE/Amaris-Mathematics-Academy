import assert from "node:assert/strict";
import test from "node:test";
import { fetchPrivateUpstream } from "../lib/private-upstream.ts";

test("credential-bearing classroom requests never follow redirects", async () => {
  for (const status of [301, 303, 307, 308]) {
    let count = 0;
    const request = async (_url: string | URL | Request, init?: RequestInit) => {
      count += 1;
      assert.equal(init?.redirect, "manual");
      return new Response("fixture", { status, headers: { Location: "https://not-the-fixture.example.test/" } });
    };
    await assert.rejects(
      fetchPrivateUpstream("https://backend.example.test/", { headers: { Authorization: "Bearer fixture-only" } }, request),
      /unexpected redirect/,
    );
    assert.equal(count, 1);
  }
});

test("private range and access-denied replies are preserved", async () => {
  for (const status of [206, 403]) {
    const upstream = new Response("fixture", { status });
    const returned = await fetchPrivateUpstream("https://backend.example.test/", {}, async () => upstream);
    assert.equal(returned, upstream);
  }
});
