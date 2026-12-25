import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import test from "node:test";
import { stripTypeScriptTypes } from "node:module";

const source = await readFile(new URL("../nitro.config.ts", import.meta.url), "utf8");
const code = Buffer.from(stripTypeScriptTypes(source)).toString("base64");
const { default: config } = await import(`data:text/javascript;base64,${code}`);

test("no page can be framed by another site, and student pages keep their stricter policy", () => {
  assert.equal(config.routeRules["/**"].headers["x-frame-options"], "DENY");
  assert.equal(config.routeRules["/**"].headers["x-content-type-options"], "nosniff");
  assert.match(config.routeRules["/**"].headers["content-security-policy"], /frame-ancestors 'none'/);
  assert.match(config.routeRules["/**"].headers["strict-transport-security"], /max-age=31536000/);
  assert.match(config.routeRules["/dashboard/**"].headers["content-security-policy"], /frame-ancestors 'none'/);
});

test("uploads to private storage are allowed on every page, because a link keeps the first page's policy", async () => {
  const worker = await readFile(new URL("../worker/index.ts", import.meta.url), "utf8");
  assert.match(worker, /"connect-src 'self' [^"]*https:\/\/\*\.s3\.eu-north-1\.amazonaws\.com[^"]*"/);
  assert.doesNotMatch(worker, /csp\.replace\(/);
});
