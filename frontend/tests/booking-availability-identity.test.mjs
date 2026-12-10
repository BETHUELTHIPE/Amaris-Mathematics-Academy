import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

const api = readFileSync(new URL("../lib/student-api.ts", import.meta.url), "utf8");
const page = readFileSync(new URL("../app/book-online-live-class/page.tsx", import.meta.url), "utf8");

test("the verified booking view never uses the anonymous slot lookup", () => {
  assert.ok(page.indexOf("await requireVerifiedStudent(") < page.indexOf("await getVerifiedLiveClassSlots("));
  assert.match(page, /await getVerifiedLiveClassSlots\(/);
  assert.doesNotMatch(page, /await getLiveClassSlots\(/);
});

test("booking availability uses the bearer-authenticated no-store API request", () => {
  const request = api.slice(api.indexOf("async function studentFetch<"), api.indexOf("export async function getVerifiedLiveClassSlots"));
  const helper = api.slice(api.indexOf("export async function getVerifiedLiveClassSlots"), api.indexOf("async function checkoutKey"));
  assert.match(request, /Authorization: `Bearer /);
  assert.match(request, /cache: "no-store"/);
  assert.match(helper, /await studentFetch<unknown>\(`\/live-classes\/slots\//);
  assert.doesNotMatch(helper, /getLiveClassSlots\(|\bfetch\(/);
});
