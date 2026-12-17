import assert from "node:assert/strict";
import { test } from "node:test";
import { readFileSync } from "node:fs";
import { assistantRequestOrigin } from "../lib/assistant-request-origin.ts";

test("proxy-terminated HTTPS matches the browser without downgrading confirmation", () => {
  const origin = assistantRequestOrigin(new Request("http://private-app:3000/api/homework/SYNTHETIC", { headers: {
    host: "staging.example.test", "x-forwarded-proto": "https", "x-forwarded-host": "staging.example.test",
    origin: "https://staging.example.test",
  }}));
  assert.equal(origin, "https://staging.example.test");
  assert.equal(new URL("/book-online-live-class/confirmation", origin).href,
     "https://staging.example.test/book-online-live-class/confirmation");
});

test("forwarded-host mismatches do not choose a write origin", () => {
  const request = new Request("http://private-app:3000/api/homework/SYNTHETIC", { headers: {
    host: "staging.example.test", "x-forwarded-proto": "https", "x-forwarded-host": "outside.example.test",
    origin: "https://outside.example.test",
  }});
  assert.notEqual(assistantRequestOrigin(request), request.headers.get("origin"));
});

test("homework POST uses the existing ingress origin guard before private authorization", () => {
  const code = readFileSync(new URL("../app/api/homework/[reference]/route.ts", import.meta.url),"utf8");
  assert.match(code, /const origin = externalRequestOrigin\(request\);/);
  assert.match(code, /request\.headers\.get\("origin"\) !== origin/);
  assert.match(code, /new URL\("\/book-online-live-class\/confirmation", origin\)/);
  assert.ok(code.indexOf('request.headers.get("origin") !== origin') < code.indexOf('await backend(reference, "student")'));
});
