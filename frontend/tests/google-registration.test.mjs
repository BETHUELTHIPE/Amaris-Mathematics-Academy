import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import { getSiteUrl, isGoogleSignInAvailable } from "../lib/supabase/config.ts";

const source = (path) => readFileSync(new URL(path, import.meta.url), "utf8");
const registration = source("../app/register/page.tsx");
const login = source("../app/login/page.tsx");
const actions = source("../app/auth/actions.ts");
const callback = source("../app/auth/callback/route.ts");
const button = source("../components/site/google-auth-button.tsx");
const identity = source("../lib/auth.ts");

test("students register by email only, without a Google registration button", () => {
  assert.doesNotMatch(registration, /GoogleAuthButton|Register with Google|or register with email/);
  assert.match(registration, /<form action=\{registerAction\}/);
  assert.match(registration, /name="terms"/);
  assert.match(registration, /name="password"/);
});

test("Google is shown when available and email login remains available", () => {
  assert.match(login, /googleEnabled &&/);
  assert.match(login, /isGoogleSignInAvailable\(\)/);
  assert.match(login, /GoogleAuthButton label="Sign in with Google"/);
  assert.match(login, /<form action=\{loginAction\}/);
});

test("Google OAuth redirects through the local PKCE callback", () => {
  assert.match(button, /action=\{googleAuthAction\}/);
  assert.match(actions, /provider: "google"/);
  assert.match(actions, /safeRelativePath\(String\(formData.get\("next"\)/);
  assert.match(actions, /getSiteUrl\(\)\}\/auth\/callback/);
});

test("callback verifies the session and confines redirects to safe relative paths", () => {
  assert.match(callback, /exchangeCodeForSession\(code\)/);
  assert.match(callback, /supabase.auth.getUser\(\)/);
  assert.match(callback, /safeRelativePath\(/);
  assert.match(callback, /email_confirmed_at/);
});

test("verified student identity uses the authoritative Supabase user record and Google names", () => {
  assert.match(identity, /supabase\.auth\.getClaims\(\)/);
  assert.match(identity, /supabase\.auth\.getUser\(\)/);
  assert.match(identity, /userData\.user\.id !== data\.claims\.sub/);
  assert.match(identity, /Boolean\(userData\.user\.email_confirmed_at\)/);
  assert.match(identity, /metadata\.given_name/);
  assert.match(identity, /metadata\.family_name/);
  assert.doesNotMatch(identity, /claims\.email_verified/);
});

test("Google callback uses SITE_URL when set and never reads a hosting-provider variable", () => {
  const originalSite = process.env.SITE_URL;
  try {
    process.env.SITE_URL = "https://students.example.test/";
    assert.equal(getSiteUrl(), "https://students.example.test");
    delete process.env.SITE_URL;
    assert.match(getSiteUrl(), /^https:\/\/[^/]+$/);
  } finally {
    if (originalSite === undefined) delete process.env.SITE_URL;
    else process.env.SITE_URL = originalSite;
  }
});

test("Google sign-in remains on login, with no Google signup or GitHub social options", () => {
  assert.match(login, /GoogleAuthButton label="Sign in with Google"/);
  assert.doesNotMatch(registration, /GoogleAuthButton|Register with Google/);
  for (const page of [login, registration]) {
    assert.doesNotMatch(page, /GitHubAuthButton|GithubAuthButton|githubAuthAction/i);
    assert.doesNotMatch(page, /provider:\s*["']github["']/i);
    assert.doesNotMatch(page, /(?:Sign in|Continue|Register) with GitHub/i);
  }
  assert.match(actions, /provider:\s*"google"/);
  assert.doesNotMatch(actions, /provider:\s*"github"/);
  assert.doesNotMatch(button, /github\.com|githubAuthAction/i);
});

test("provider availability follows the active Supabase project's settings", async (t) => {
  const originalUrl = process.env.SUPABASE_URL;
  const originalKey = process.env.SUPABASE_PUBLISHABLE_KEY;
  const originalFetch = globalThis.fetch;
  process.env.SUPABASE_URL = "https://auth.example.test";
  process.env.SUPABASE_PUBLISHABLE_KEY = "synthetic-publishable-key";
  t.after(() => {
    if (originalUrl === undefined) delete process.env.SUPABASE_URL;
    else process.env.SUPABASE_URL = originalUrl;
    if (originalKey === undefined) delete process.env.SUPABASE_PUBLISHABLE_KEY;
    else process.env.SUPABASE_PUBLISHABLE_KEY = originalKey;
    globalThis.fetch = originalFetch;
  });

  const requests = [];
  globalThis.fetch = async (url, options) => {
    requests.push({ url: String(url), key: options.headers.apikey });
    return Response.json({ external: { google: requests.length === 1 } });
  };
  assert.equal(await isGoogleSignInAvailable(), true);
  assert.equal(await isGoogleSignInAvailable(), false);
  assert.deepEqual(requests[0], {
    url: "https://auth.example.test/auth/v1/settings",
    key: "synthetic-publishable-key",
  });

  globalThis.fetch = async () => new Response("", { status: 503 });
  assert.equal(await isGoogleSignInAvailable(), false);
  globalThis.fetch = async () => { throw new Error("Synthetic network failure"); };
  assert.equal(await isGoogleSignInAvailable(), false);
});
