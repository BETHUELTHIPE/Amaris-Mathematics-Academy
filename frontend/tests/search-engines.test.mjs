import assert from "node:assert/strict";
import { existsSync } from "node:fs";
import test from "node:test";
import { isPublicWebsite, publicPages } from "../lib/public-pages.ts";

test("search engines may list the real website but never a test copy", () => {
  assert.equal(isPublicWebsite("https://academy.example"), true);
  for (const copy of ["https://16.171.164.5", "https://[::1]", "https://localhost", "http://academy.example"]) {
    assert.equal(isPublicWebsite(copy), false, copy);
  }
});

test("every page listed for search engines exists", () => {
  for (const path of publicPages) {
    assert.ok(existsSync(new URL(`../app${path === "/" ? "" : path}/page.tsx`, import.meta.url)), path);
  }
});
