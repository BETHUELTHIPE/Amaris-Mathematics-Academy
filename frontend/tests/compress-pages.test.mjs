import assert from "node:assert/strict";
import test from "node:test";
import { brotliDecompressSync, createBrotliDecompress, gunzipSync } from "node:zlib";
import { compressPage } from "../node/compress-pages.mjs";

const html = "<p>Grade 10 algebra</p>".repeat(500);
const ask = (headers = {}, init = {}) => new Request("http://site.test/", { headers: { "accept-encoding": "gzip, deflate, br", ...headers }, ...init });
const page = (headers = {}, body = html, status = 200) => new Response(body, { status, headers: { "content-type": "text/html; charset=utf-8", ...headers } });
const bytes = async (response) => Buffer.from(await response.arrayBuffer());

test("a page is sent compressed and reads the same", async () => {
  const brotli = compressPage(ask(), page({ "content-length": String(html.length), etag: '"a"' }));
  assert.equal(brotli.headers.get("content-encoding"), "br");
  assert.equal(brotli.headers.get("content-length"), null);
  assert.equal(brotli.headers.get("etag"), 'W/"a"');
  const small = await bytes(brotli);
  assert.ok(small.length < html.length / 5);
  assert.equal(brotliDecompressSync(small).toString(), html);

  const gzip = compressPage(ask({ "accept-encoding": "gzip, br;q=0" }), page({}, html, 404));
  assert.equal(gzip.status, 404);
  assert.equal(gunzipSync(await bytes(gzip)).toString(), html);
});

test("cookies set by a page and its other headers are kept", () => {
  const reply = page({ vary: "RSC", "x-frame-options": "DENY" });
  reply.headers.append("set-cookie", "a=1");
  reply.headers.append("set-cookie", "b=2");
  const sent = compressPage(ask(), reply);
  assert.deepEqual(sent.headers.getSetCookie(), ["a=1", "b=2"]);
  assert.equal(sent.headers.get("vary"), "RSC, Accept-Encoding");
  assert.equal(sent.headers.get("x-frame-options"), "DENY");
});

test("a private page asked for by another site is never compressed", () => {
  const encoding = (headers) => compressPage(ask({ cookie: "sb-x-auth-token=1", ...headers }), page()).headers.get("content-encoding");
  assert.equal(encoding({ "sec-fetch-site": "cross-site" }), null);
  assert.equal(encoding({ "sec-fetch-site": "same-site" }), null);
  assert.equal(encoding({}), null);
  assert.equal(encoding({ "sec-fetch-site": "same-origin" }), "br");
  assert.equal(encoding({ "sec-fetch-site": "none" }), "br");
});

test("pictures, live streams, small and already compressed replies are left alone", () => {
  const untouched = [
    page({ "content-type": "image/webp" }),
    page({ "content-type": "text/event-stream" }),
    page({ "content-encoding": "br" }),
    page({ "cache-control": "no-transform" }),
    page({ "content-length": "20" }, "x".repeat(20)),
    new Response(null, { status: 304, headers: { "content-type": "text/html" } }),
  ];
  for (const reply of untouched) assert.equal(compressPage(ask(), reply), reply);
  assert.equal(compressPage(ask({ "accept-encoding": "identity" }), page()).headers.get("content-encoding"), null);
});

test("the first part of a page arrives before the last part is ready", async () => {
  let finish;
  const body = new ReadableStream({
    start(controller) {
      controller.enqueue(new TextEncoder().encode("<h1>Your lessons</h1>"));
      finish = () => { controller.enqueue(new TextEncoder().encode("<p>Done</p>")); controller.close(); };
    },
  });
  const reader = compressPage(ask(), page({}, body)).body.getReader();
  const unpack = createBrotliDecompress();
  const first = new Promise((resolve) => unpack.once("data", (text) => resolve(text.toString())));
  unpack.write((await reader.read()).value);
  assert.equal(await first, "<h1>Your lessons</h1>");
  finish();
  await reader.cancel();
  unpack.destroy();
});
