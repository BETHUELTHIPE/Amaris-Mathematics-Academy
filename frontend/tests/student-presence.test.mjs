import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import { after, test } from "node:test";
import { fileURLToPath } from "node:url";
import vm from "node:vm";
import { createServer } from "vite";

const root = fileURLToPath(new URL("..", import.meta.url));
const state = globalThis.__amarisPresenceTest = { token: "token", status: 204, sent: [] };
const vite = await createServer({ cacheDir: `node_modules/.vite/test-${process.pid}`,
  root, configFile: false, appType: "custom", resolve: { alias: { "@": root } },
  server: { middlewareMode: true, hmr: false, ws: false },
  plugins: [{
    name: "presence-route-fixture",
    enforce: "pre",
    resolveId(id) {
      if (id === "cloudflare:workers") return "\0presence:env";
      if (id === "next/server") return "\0presence:next";
      if (/\/lib\/library-api(?:\.ts)?$/.test(id)) return "\0presence:library-api";
      if (/\/lib\/auth(?:\.ts)?$/.test(id)) return "\0presence:auth";
      if (/\/lib\/private-upstream(?:\.ts)?$/.test(id)) return "\0presence:upstream";
    },
    load(id) {
      if (id === "\0presence:env") return 'export const env = { CMS_API_URL: "https://cms.example.test/api/v1" };';
      if (id === "\0presence:next") return "export const NextResponse = Response;";
      if (id === "\0presence:library-api") return "export class LibraryError extends Error {}";
      if (id === "\0presence:auth") return "export const getVerifiedStudentRequestToken = async () => globalThis.__amarisPresenceTest.token;";
      if (id === "\0presence:upstream") return `export async function fetchPrivateUpstream(url, options) {
        const state = globalThis.__amarisPresenceTest;
        if (state.status === 0) throw new Error("fixture outage");
        state.sent.push([String(url), options]);
        return new Response(null, { status: state.status });
      }`;
    },
  }],
});
after(async () => { delete globalThis.__amarisPresenceTest; await vite.close(); });
const { POST } = await vite.ssrLoadModule("/app/api/student-presence/route.ts");

const post = (body, origin = "https://amaris.example.test") => POST(new Request("https://amaris.example.test/api/student-presence", {
  method: "POST", headers: { Origin: origin, "Content-Type": "application/json" }, body: typeof body === "string" ? body : JSON.stringify(body),
}));

test("the page of a signed-in student reaches the academy with their own sign-in", async () => {
  const response = await post({ path: "/learn/algebra/factors", typed: "secret" });
  assert.equal(response.status, 204);
  assert.match(response.headers.get("cache-control"), /no-store/);
  const [url, options] = state.sent.pop();
  assert.equal(url, "https://cms.example.test/api/v1/student/presence/");
  assert.equal(options.headers.Authorization, "Bearer token");
  assert.deepEqual(JSON.parse(options.body), { path: "/learn/algebra/factors" });
});

test("other sites, queries, bad bodies and visitors are refused before anything is sent", async () => {
  state.sent = [];
  assert.equal((await post({ path: "/dashboard" }, "https://elsewhere.example.test")).status, 403);
  for (const body of [{ path: "/dashboard?token=1" }, { path: "https://x.test" }, { path: 4 }, {}, "null", "{", `"${"a".repeat(2000)}"`]) {
    assert.equal((await post(body)).status, 400, JSON.stringify(body).slice(0, 40));
  }
  state.token = null;
  assert.equal((await post({ path: "/dashboard" })).status, 401);
  state.token = "token";
  assert.deepEqual(state.sent, []);
});

test("an academy error is passed on without its details", async () => {
  for (const [from, to] of [[403, 403], [429, 429], [500, 503], [0, 503]]) {
    state.status = from;
    assert.equal((await post({ path: "/dashboard" })).status, to);
  }
});

test("the page script tells once a minute, on a new page at once, and never while hidden or signed out", async () => {
  const source = await readFile(new URL("../public/student-presence.js", import.meta.url), "utf8");
  const calls = [];
  let tick, clock = 1_000_000, status = 204;
  const context = {
    window: {}, location: { pathname: "/dashboard" }, Date: { now: () => clock },
    document: { visibilityState: "visible", addEventListener() {} },
    setInterval: (run) => { tick = run; },
    fetch: async (url, options) => { calls.push([url, JSON.parse(options.body).path]); return { status }; },
  };
  vm.runInNewContext(source, context);
  vm.runInNewContext(source, context);
  assert.deepEqual(calls, [["/api/student-presence", "/dashboard"]]);
  await tick();
  assert.equal(calls.length, 1);
  context.location.pathname = "/dashboard/library";
  await tick();
  assert.equal(calls.at(-1)[1], "/dashboard/library");
  clock += 61_000;
  context.document.visibilityState = "hidden";
  await tick();
  assert.equal(calls.length, 2);
  context.document.visibilityState = "visible";
  status = 401;
  await tick();
  assert.equal(calls.length, 3);
  clock += 61_000;
  await tick();
  assert.equal(calls.length, 3);
});

test("only signed-in, verified students load the script", async () => {
  const controls = await readFile(new URL("../components/site/auth-controls.tsx", import.meta.url), "utf8");
  assert.match(controls, /state === "verified" && <script src="\/student-presence\.js" async \/>/);
  const layout = await readFile(new URL("../app/layout.tsx", import.meta.url), "utf8");
  assert.doesNotMatch(layout, /student-presence/);
});
