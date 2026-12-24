import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { setTimeout as wait } from "node:timers/promises";

const origin = "http://127.0.0.1:3791";
const processHandle = spawn(process.execPath, [".output/server/index.mjs"], {
  env: { PATH: process.env.PATH, NODE_ENV: "production", HOST: "127.0.0.1",
    PORT: "3791", NITRO_PORT: "3791", SITE_URL: origin },
  stdio: "ignore",
});

const request = (path) => fetch(origin + path, { redirect: "manual", signal: AbortSignal.timeout(3000) });
const expected = [
  "base-uri 'self'", "object-src 'none'", "frame-ancestors 'none'",
  "form-action 'self' https://www.payfast.co.za https://sandbox.payfast.co.za",
  "frame-src 'self' https://www.youtube-nocookie.com https://player.vimeo.com",
];
try {
  let ready = false;
  for (let attempt = 0; attempt < 50; attempt += 1) {
    try { await request("/login"); ready = true; break; } catch { await wait(180); }
  }
  assert.ok(ready, "Built ECS frontend never started");
  for (const path of ["/dashboard", "/dashboard/library", "/checkout/synthetic-audit",
    "/book-online-live-class", "/request-a-video", "/api/video-requests/checkout",
    "/learn/synthetic-audit/synthetic-lesson"]) {
    const response = await request(path);
    const directives = (response.headers.get("content-security-policy") ?? "")
      .split(";").map((entry) => entry.trim()).filter(Boolean);
    for (const directive of expected) assert.ok(directives.includes(directive), path + " missing: " + directive);
    assert.equal(response.headers.get("x-frame-options"), "DENY", path);
    assert.equal(response.headers.get("x-content-type-options"), "nosniff", path);
    assert.ok(!String(response.headers.get("cache-control")).includes("public"), path);
    console.log("ECS_STUDENT_RESPONSE_POLICY_OK", response.status, path);
  }
} finally {
  processHandle.kill("SIGTERM");
}
