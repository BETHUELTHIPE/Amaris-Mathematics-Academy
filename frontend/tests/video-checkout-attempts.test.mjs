import assert from "node:assert/strict";
import { File } from "node:buffer";
import test from "node:test";
import { readFile } from "node:fs/promises";
import { createVideoCheckoutAttempts } from "../lib/video-checkout-attempts.mjs";

function details(topic = "Algebra") {
  const data = new FormData();
  for (const [field, value] of Object.entries({
    topic, programme: "caps", subject: "mathematics", level: "Grade 12", request_type: "chapter_topic",
    instructions: "Explain the method", preferred_duration_minutes: "60", explanation_style: "Worked example",
  })) data.set(field, value);
  return data;
}

function upload(contents, name = "paper.pdf") {
  return new File([contents], name, { type: "application/pdf", lastModified: 1234 });
}

test("a lost response after the backend wrote checkout can retry without a second order", async () => {
  const checkout = createVideoCheckoutAttempts();
  const orders = new Map();
  async function submit(loseResponse = false) {
    const key = await checkout.keyFor(details(), [upload("synthetic attachment")]);
    if (!orders.has(key)) orders.set(key, `ORDER-${orders.size + 1}`);
    if (loseResponse) throw new Error("connection interrupted after writing the order");
    return orders.get(key);
  }
  await assert.rejects(submit(true), /connection interrupted/);
  assert.equal(await submit(), "ORDER-1");
  assert.equal(orders.size, 1);
});

test("material scalar or byte changes make a distinct intent; returning to exact details reuses it", async () => {
  const checkout = createVideoCheckoutAttempts();
  const first = await checkout.keyFor(details(), [upload("same length A")]);
  const differentBytes = await checkout.keyFor(details(), [upload("same length B")]);
  const differentName = await checkout.keyFor(details(), [upload("same length A", "other-paper.pdf")]);
  const differentTopic = await checkout.keyFor(details("Geometry"), [upload("same length A")]);
  assert.equal(new Set([first, differentBytes, differentName, differentTopic]).size, 4);
  assert.equal(await checkout.keyFor(details(), [upload("same length A")]), first);
  assert.match(first, /^video-[a-f0-9]{32}$/);
  assert.notEqual(await createVideoCheckoutAttempts().keyFor(details(), [upload("same length A")]), first);
});

test("oversized or too many attachments are rejected before any file is read", async () => {
  const checkout = createVideoCheckoutAttempts();
  const blocked = { size: 11 * 1024 * 1024, arrayBuffer: () => assert.fail("must not read rejected file") };
  await assert.rejects(checkout.keyFor(details(), [blocked]), /25 MB/);
  await assert.rejects(checkout.keyFor(details(), Array(6).fill(upload("x"))), /up to five/);
});

test("checkout controls wait for client hydration before accepting input", async () => {
  const file = await readFile(new URL("../components/site/video-request-form.tsx", import.meta.url), "utf8");
  assert.match(file, /const serverSnapshot = \(\) => false/);
  assert.match(file, /<fieldset disabled=\{!hydrated \|\| submitting\}/);
  assert.match(file, /if \(!hydrated \|\| inFlight\.current\) return/);
});
