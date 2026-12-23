import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import { googleSignInErrorPath, isGoogleSignInMessage } from "../lib/google-sign-in.ts";
import { isGoogleSignInAvailable } from "../lib/supabase/config.ts";

test("Google availability requires a successful explicit provider flag", async (t) => {
  const originalUrl = process.env.SUPABASE_URL;
  const originalKey = process.env.SUPABASE_PUBLISHABLE_KEY;
  t.after(() => {
    if (originalUrl === undefined) delete process.env.SUPABASE_URL;
    else process.env.SUPABASE_URL = originalUrl;
    if (originalKey === undefined) delete process.env.SUPABASE_PUBLISHABLE_KEY;
    else process.env.SUPABASE_PUBLISHABLE_KEY = originalKey;
  });
  delete process.env.SUPABASE_URL;
  const fetchMock = t.mock.method(globalThis, "fetch", async () => {
    throw new Error("missing config must not call upstream");
  });
  assert.equal(await isGoogleSignInAvailable(), false);
  assert.equal(fetchMock.mock.callCount(), 0);
  process.env.SUPABASE_URL = "https://auth.example.test";
  process.env.SUPABASE_PUBLISHABLE_KEY = "public-test-key";

  for (const [payload, status, expected] of [
    [{external:{google:true}}, 200, true],
    [{external:{google:false}}, 200, false],
    [{external:{google:"true"}}, 200, false],
    [{}, 200, false],
    [{external:{google:true}}, 503, false],
  ]) {
    fetchMock.mock.mockImplementationOnce(async (url, options) => {
      assert.equal(String(url), "https://auth.example.test/auth/v1/settings");
      assert.equal(options.redirect, "manual");
      assert.equal(options.headers.apikey, "public-test-key");
      return Response.json(payload, {status});
    });
    assert.equal(await isGoogleSignInAvailable(), expected);
  }
  assert.equal(await isGoogleSignInAvailable(), false, "network errors fail closed");
});

test("the shared button and server action both respect the provider gate", () => {
  const button = readFileSync(new URL("../components/site/google-auth-button.tsx", import.meta.url), "utf8");
  const actions = readFileSync(new URL("../app/auth/actions.ts", import.meta.url), "utf8");
  assert.match(button, /if \(!await isGoogleSignInAvailable\(\)\) return null;/);
  const action = actions.slice(actions.indexOf("export async function googleAuthAction"), actions.indexOf("export async function forgotPasswordAction"));
  assert.match(action, /if \(!await isGoogleSignInAvailable\(\)\)[\s\S]*?signInWithOAuth/);
});

test("a failed Google sign-in returns to the page it started from", () => {
  const target = (next) => new URL(googleSignInErrorPath(next, "failed"), "https://site.test");
  assert.equal(target("/tutor/dashboard").pathname, "/tutor/login");
  assert.equal(target("/tutor/apply").pathname, "/tutor/apply/login");
  assert.equal(target("/tutors-page").pathname, "/login");
  const student = target("/dashboard/orders?page=2");
  assert.equal(student.pathname, "/login");
  assert.equal(student.searchParams.get("next"), "/dashboard/orders?page=2");
  assert.ok(isGoogleSignInMessage(student.searchParams.get("error")));
  assert.equal(isGoogleSignInMessage("Call this number"), false);
});
