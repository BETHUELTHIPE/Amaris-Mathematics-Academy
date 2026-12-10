import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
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
      assert.equal(options.redirect, "error");
      assert.equal(options.headers.apikey, "public-test-key");
      return Response.json(payload, {status});
    });
    assert.equal(await isGoogleSignInAvailable(), expected);
  }
  assert.equal(await isGoogleSignInAvailable(), false, "network errors fail closed");
});

test("the login page and server action both respect the provider gate", () => {
  const login = readFileSync(new URL("../app/login/page.tsx", import.meta.url), "utf8");
  const actions = readFileSync(new URL("../app/auth/actions.ts", import.meta.url), "utf8");
  assert.match(login, /offerGoogle\s*&&[\s\S]*?<GoogleAuthButton/);
  assert.match(login, /action=\{loginAction\}/);
  assert.match(login, /action=\{sendLoginCodeAction\}/);
  const action = actions.slice(actions.indexOf("export async function googleAuthAction"), actions.indexOf("export async function forgotPasswordAction"));
  assert.match(action, /if\s*\(!await isGoogleSignInAvailable\(\)\)[\s\S]*?signInWithOAuth/);
});
