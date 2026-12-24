import assert from "node:assert/strict";
import test, { after, beforeEach } from "node:test";
import { fileURLToPath } from "node:url";
import { createServer } from "vite";
import { hasTutorRequestAuthentication } from "../lib/math-tutor-auth-path.ts";

const root = fileURLToPath(new URL("..", import.meta.url));
const fixture = globalThis.__mathMediaAuthFixture = {};
const synthetic = "\0amaris-math-media-fixture:";
const oldUrl = process.env.SUPABASE_URL;
const oldKey = process.env.SUPABASE_PUBLISHABLE_KEY;
process.env.SUPABASE_URL = "https://auth.example.test";
process.env.SUPABASE_PUBLISHABLE_KEY = "test-publishable-key";

const vite = await createServer({ cacheDir: `node_modules/.vite/test-${process.pid}`,
  root, configFile: false, server: { middlewareMode: true, hmr: false, ws: false },
  resolve: { alias: { "@": root } },
  plugins: [{
    name: "test-math-media-auth",
    enforce: "pre",
    resolveId(id) {
      if (id.endsWith("/lib/supabase/server") || id === "next/navigation") return synthetic + id;
    },
    load(id) {
      if (!id.startsWith(synthetic)) return;
      if (id.endsWith("next/navigation")) return 'export function redirect() { throw Error("Unexpected redirect"); }';
      return `export async function createSupabaseServerClient() {
        const f = globalThis.__mathMediaAuthFixture;
        return { auth: {
          getSession: async () => ({ data: { session: f.session }, error: null }),
          getUser: async token => { f.received.push(token); return { data: { user: f.user }, error: f.error }; },
          getClaims: async () => { throw Error("Byte ranges must not make an extra auth call."); },
        }};
      }`;
    },
  }],
});
const { getVerifiedStudentRequestToken } = await vite.ssrLoadModule("/lib/auth.ts");
beforeEach(() => {
  fixture.received = [];
  fixture.session = { access_token: "fictional-access-token", user: { id: "fictional-owner" } };
  fixture.user = { id: "fictional-owner", email_confirmed_at: "2026-01-01" };
  fixture.error = null;
});
after(async () => {
  if (oldUrl === undefined) delete process.env.SUPABASE_URL; else process.env.SUPABASE_URL = oldUrl;
  if (oldKey === undefined) delete process.env.SUPABASE_PUBLISHABLE_KEY; else process.env.SUPABASE_PUBLISHABLE_KEY = oldKey;
  delete globalThis.__mathMediaAuthFixture;
  await vite.close();
});

test("range authentication verifies the exact token once on the authoritative server", async () => {
  assert.equal(await getVerifiedStudentRequestToken(), "fictional-access-token");
  assert.deepEqual(fixture.received, ["fictional-access-token"]);
});

test("missing cookies, mismatched subjects, unverified emails and rejected tokens all fail closed", async () => {
  fixture.session = null;
  assert.equal(await getVerifiedStudentRequestToken(), null);
  assert.deepEqual(fixture.received, []);
  fixture.session = { access_token: "fictional-access-token", user: { id: "fictional-owner" } };
  fixture.user = { id: "another-account", email_confirmed_at: "2026-01-01" };
  assert.equal(await getVerifiedStudentRequestToken(), null);
  fixture.user = { id: "fictional-owner", email_confirmed_at: null };
  assert.equal(await getVerifiedStudentRequestToken(), null);
  fixture.user.email_confirmed_at = "2026-01-01";
  fixture.error = { message: "Fixture rejection" };
  assert.equal(await getVerifiedStudentRequestToken(), null);
});



test("only Tutor APIs that perform their own authentication skip the page session refresh", () => {
  const root = "/dashboard/ai-math-tutor";
  for (const path of [root + "/vault", root + "/vault/fixture/watch", root + "/activities", root + "/activities/fixture/pdf"]) {
    assert.equal(hasTutorRequestAuthentication(path), true);
  }
  for (const path of [root, root + "/solve", root + "/guardian", root + "/vault-elsewhere", "/dashboard/library"]) {
    assert.equal(hasTutorRequestAuthentication(path), false);
  }
});
