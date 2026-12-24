import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import { registerHooks } from "node:module";
import test from "node:test";
import { programmes } from "../lib/booking-grade-levels.mjs";

registerHooks({
  resolve(specifier, context, nextResolve) {
    if (specifier === "cloudflare:workers") {
      return { shortCircuit: true, url: "data:text/javascript,export const env = {};" };
    }
    return nextResolve(specifier, context);
  },
});

const page = await readFile(new URL("../app/request-a-video/page.tsx", import.meta.url), "utf8");
const form = await readFile(
  new URL("../components/site/video-request-form.tsx", import.meta.url),
  "utf8",
);
const confirmation = await readFile(
  new URL("../app/request-a-video/confirmation/page.tsx", import.meta.url),
  "utf8",
);
const proxy = await readFile(
  new URL("../app/api/video-requests/checkout/route.ts", import.meta.url),
  "utf8",
);
const dashboard = await readFile(new URL("../app/dashboard/page.tsx", import.meta.url), "utf8");

test("request-a-video page requires a verified student and explains the paid queue", () => {
  assert.match(page, /requireVerifiedStudent\("\/request-a-video"\)/);
  assert.match(page, /Payment is verified before your permanent ticket enters the tutor queue/);
  assert.match(page, /Supporting documents are stored in the private student bucket/);
});

test("request form supports all programmes, secure files and server-priced checkout", async () => {
  assert.deepEqual(programmes.map(([, label]) => label), ["CAPS", "IEB", "TVET", "University"]);
  assert.match(form, /<CurriculumFields/);
  assert.match(form, /application\/pdf,image\/jpeg,image\/png/);
  assert.match(form, /Maximum 1 GB per file/);
  assert.match(form, /Server-priced/);
  assert.ok(form.includes("<PayFastHostedCheckout checkout={checkout}"));
  const hostedForm = await readFile(new URL("../components/site/payfast-hosted-checkout.tsx", import.meta.url), "utf8");
  assert.match(hostedForm, /Continue to PayFast/);
  assert.doesNotMatch(form, /localStorage|sessionStorage/);
});

test("checkout proxy forwards the authenticated multipart request without exposing credentials", () => {
  assert.match(proxy, /createStudentVideoRequestCheckout/);
  assert.match(proxy, /request\.formData\(\)/);
  assert.match(proxy, /await getStudentIdentity\(\)/);
  assert.match(proxy, /status: student \? 403 : 401/);
  assert.match(proxy, /Cross-site video requests are not allowed/);
  assert.doesNotMatch(proxy, /SUPABASE_SERVICE_ROLE|PAYFAST_MERCHANT_KEY|PAYFAST_PASSPHRASE/);
});

test("completed videos are only rendered from authenticated status data", () => {
  assert.match(confirmation, /requireVerifiedStudent/);
  assert.match(confirmation, /item\?\.status === "ready" && item\.video/);
  assert.match(confirmation, /youtube-nocookie\.com\/embed/);
  assert.match(confirmation, /controlsList="nodownload"/);
  assert.match(confirmation, /provider === "vimeo" && item\.video\.playback_url/);
  assert.match(confirmation, /provider === "s3" && item\.video\.playback_url/);
  assert.match(dashboard, /getStudentVideoRequests/);
  assert.match(dashboard, /My requested videos/);
});

test("video checkout security headers permit PayFast and embedded lessons while keeping responses private", async () => {
  const workerUrl = new URL("../dist/server/index.js", import.meta.url);
  workerUrl.searchParams.set("video-security-test", `${process.pid}-${Date.now()}`);
  const { default: worker } = await import(workerUrl.href);
  const response = await worker.fetch(
    new Request("https://example.test/api/video-requests/checkout", {
      method: "POST",
      headers: { "cf-connecting-ip": "203.0.113.11" },
    }),
    { CHECKOUT_RATE_LIMITER: { limit: async () => ({ success: false }) } },
    { waitUntil() {}, passThroughOnException() {} },
  );
  assert.equal(response.status, 429);
  assert.equal(response.headers.get("cache-control"), "private, no-store, max-age=0");
  assert.match(response.headers.get("vary") ?? "", /Cookie/i);
  const policy = response.headers.get("content-security-policy") ?? "";
  assert.match(policy, /form-action 'self' https:\/\/www\.payfast\.co\.za https:\/\/sandbox\.payfast\.co\.za;/);
  assert.match(policy, /frame-src 'self' https:\/\/www\.youtube-nocookie\.com https:\/\/player\.vimeo\.com;/);
  assert.match(policy, /frame-ancestors 'none'/);
  assert.match(policy, /object-src 'none'/);
});


test("the payment summary takes focus, so it is in view after the long form", () => {
  assert.match(form, /if \(checkout\) summaryHeading\.current\?\.focus\(\)/);
  assert.match(form, /<h2 ref=\{summaryHeading\} tabIndex=\{-1\}/);
});
