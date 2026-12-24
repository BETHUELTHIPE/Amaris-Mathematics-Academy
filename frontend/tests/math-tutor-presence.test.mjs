import assert from "node:assert/strict";
import test, { after, beforeEach } from "node:test";
import { fileURLToPath } from "node:url";
import { createServer } from "vite";
import { TutorPresenceCadence } from "../lib/math-tutor-presence.ts";

const root = fileURLToPath(new URL("..", import.meta.url));
const originalFetch = globalThis.fetch;
const fixture = globalThis.__mathPresenceFixture = {};
const fake = "\0math-presence:";
const vite = await createServer({ cacheDir: `node_modules/.vite/test-${process.pid}`,
  define: { __E2E_SYNTHETIC_STUDENT__: "false", __E2E_SYNTHETIC_WORKFLOWS__: "false" },
  root, configFile: false, server: { middlewareMode: true, hmr: false, ws: false },
  resolve: { alias: { "@": root } },
  plugins: [{
    name: "math-presence-auth-fixture",
    enforce: "pre",
    resolveId(id) {
      if (id.endsWith("/lib/auth") || id.endsWith("/lib/auth.ts") ||
          ["cloudflare:workers", "next/server", "server-only"].includes(id) ||
          id.endsWith("/lib/supabase/server") || id.endsWith("/lib/supabase/server.ts")) return fake + id;
    },
    load(id) {
      if (!id.startsWith(fake)) return;
      if (id.endsWith("cloudflare:workers")) return 'export const env = { CMS_API_URL: "https://cms.example.test/api/v1" };';
      if (id.endsWith("next/server")) return 'export const NextResponse = Response;';
      if (id.endsWith("server-only")) return "export {};";
      if (id.endsWith("/lib/auth") || id.endsWith("/lib/auth.ts")) {
        return "export const getVerifiedStudentAccessToken = async () => globalThis.__mathPresenceFixture.token;" +
          "export const getStudentIdentity = async () => ({ emailVerified: true });" +
          "export const requireVerifiedStudent = getStudentIdentity;";
      }
      return 'export const createSupabaseServerClient = async () => { throw new Error("Unexpected auth fixture call"); };';
    },
  }],
});
const { POST } = await vite.ssrLoadModule("/app/dashboard/ai-math-tutor/presence/route.ts");
const { POST: solve } = await vite.ssrLoadModule("/app/dashboard/ai-math-tutor/solve/route.ts");
const origin = "https://school.example.test";
function pulse(body, supplied = {}) {
  return new Request(origin + "/dashboard/ai-math-tutor/presence", {
    method: "POST", body,
    headers: { "Content-Type": "application/json", "Origin": origin, "Sec-Fetch-Site": "same-origin", ...supplied },
  });
}
beforeEach(() => {
  fixture.token = "synthetic-owner-token";
  fixture.calls = [];
  fixture.respond = () => new Response(null, { status: 204 });
  globalThis.fetch = async (url, init) => {
    fixture.calls.push([url, init]);
    return fixture.respond();
  };
});
after(async () => {
  globalThis.fetch = originalFetch;
  delete globalThis.__mathPresenceFixture;
  await vite.close();
});

test("no pulse is emitted for idle time or hidden tab; queue clears when backgrounded", () => {
  const c = new TutorPresenceCadence();
  assert.equal(c.takePulse(1, true), false);
  c.noteInteraction(2, false);
  assert.equal(c.takePulse(2, true), false);
  c.noteInteraction(3, true);
  assert.equal(c.takePulse(3, false), false);
  c.clearInteraction();
  assert.equal(c.takePulse(4, true), false);
  c.noteInteraction(5, true);
  assert.equal(c.takePulse(30006, true), false, "backgrounded/late timer cannot resurrect activity");
  assert.equal(c.takePulse(60000, true), false);
});

test("brief new activity may queue the next signal without sending repeated idle signals", () => {
  const c = new TutorPresenceCadence();
  c.noteInteraction(10, true);
  assert.equal(c.takePulse(10, true), true);
  c.noteInteraction(15, true);
  assert.equal(c.takePulse(100, true), false);
  assert.equal(c.takePulse(20010, true), true);
  assert.equal(c.takePulse(40010, true), false);
});

test("gateway rejects cross-site, unexpected content and unsigned signals", async () => {
  assert.equal((await POST(pulse("{}", { Origin: "https://foreign.example.test" }))).status, 403);
  assert.equal((await POST(pulse("{}", { "Sec-Fetch-Site": "cross-site" }))).status, 403);
  assert.equal((await POST(pulse("{}", { "Content-Type": "text/plain" }))).status, 415);
  for (const bad of ["[]", "null", "{", '{"active":true}', '{"email":"student@example.test"}']) {
    assert.equal((await POST(pulse(bad))).status, 400);
  }
  assert.equal((await POST(pulse(" ".repeat(65)))).status, 413);
  fixture.token = null;
  assert.equal((await POST(pulse("{}"))).status, 401);
  assert.equal(fixture.calls.length, 0);
});

test("only the fixed minimal payload reaches the presence endpoint", async () => {
  for (const body of ["{}", '{"active":false}']) {
    const response = await POST(pulse(body));
    assert.equal(response.status, 204);
    assert.equal(response.headers.get("cache-control"), "private, no-store");
    const [url, init] = fixture.calls.at(-1);
    assert.equal(url, "https://cms.example.test/api/v1/student/math-tutor/presence/");
    assert.equal(init.body, body);
    assert.equal(init.redirect, "manual");
    assert.equal(init.headers.Authorization, "Bearer synthetic-owner-token");
  }
  fixture.respond = () => new Response("private internal detail", { status: 403 });
  assert.equal(await (await POST(pulse("{}"))).text(), '{"detail":"Live status is unavailable."}');
});

test("solve responses carry server-typeset formulas and pass errors through unchanged", async () => {
  const ask = () => solve(new Request(origin + "/dashboard/ai-math-tutor/solve", {
    method: "POST", body: '{"question":"x"}',
    headers: { "Content-Type": "application/json", "Origin": origin, "Sec-Fetch-Site": "same-origin" },
  }));
  fixture.respond = () => Response.json({ status: "solved", answer_latex: "x=2", answer_html: "<b>no</b>",
    steps: [{ title: "One", latex: "x^2" }] });
  const solved = await ask();
  assert.equal(solved.status, 200);
  assert.equal(solved.headers.get("content-type"), "application/json");
  const body = await solved.json();
  assert.match(body.answer_html, /^<span class="katex-display">/);
  assert.match(body.steps[0].latex_html, /katex/);
  let calls = 0;
  fixture.respond = () => calls++ ? Response.json({ detail: "Limit" }, { status: 429, headers: { "Retry-After": "60" } })
    : Response.json({ eligible: true });
  const limited = await ask();
  assert.equal(limited.status, 429);
  assert.equal(limited.headers.get("retry-after"), "60");
  assert.deepEqual(await limited.json(), { detail: "Limit" });
});
