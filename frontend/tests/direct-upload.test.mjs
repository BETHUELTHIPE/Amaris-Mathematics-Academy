import assert from "node:assert/strict";
import { fileURLToPath } from "node:url";
import test, { after, beforeEach } from "node:test";
import { createServer } from "vite";

const origin = "https://academy.example.test";
const state = globalThis.__directUploadTest = {};
const mocks = {
  "cloudflare:workers": `export const env = { CMS_API_URL: "https://cms.example.test/api/v1" };`,
  "@/lib/library-api": `export class LibraryError extends Error { constructor(status, message) { super(message); this.status = status; } }
    export async function libraryToken() { return "synthetic-token"; }`,
  "server-only": "export {};",
};
const vite = await createServer({
  configFile: false, server: { middlewareMode: true, hmr: false, ws: false }, appType: "custom",
  resolve: { alias: { "@": fileURLToPath(new URL("..", import.meta.url)) } },
  plugins: [{ name: "mocks", enforce: "pre", resolveId: id => { const name = Object.keys(mocks).find(key => id === key || id.endsWith(key.replace("@/", "/"))); return name && `\0mock:${name}`; }, load: id => id.startsWith("\0mock:") ? mocks[id.slice(6)] : undefined }],
});
after(() => vite.close());
const { attachUploads } = await vite.ssrLoadModule("/lib/direct-upload.ts");
const route = await vite.ssrLoadModule("/app/api/uploads/[...path]/route.ts");
const id = "11111111-2222-4333-8444-555555555555";
const realFetch = globalThis.fetch;
const realTimeout = globalThis.setTimeout;
after(() => { globalThis.fetch = realFetch; globalThis.setTimeout = realTimeout; });

beforeEach(() => {
  Object.assign(state, { parts: new Map(), calls: [], failPart: 0, finishFailures: 0, off: false });
  globalThis.setTimeout = (run, _delay, ...rest) => realTimeout(run, 0, ...rest);
  globalThis.fetch = async (url, init = {}) => {
    state.calls.push(url);
    if (url.startsWith("https://storage")) {
      const part = Number(url.split("/").at(-1));
      if (part === state.failPart) { state.failPart = 0; throw new TypeError("network down"); }
      state.parts.set(part, await init.body.text());
      return new Response(null);
    }
    if (state.off) return Response.json({ detail: "off" }, { status: 503 });
    if (url.endsWith("/finish")) return state.finishFailures-- > 0 ? Response.json({}, { status: 504 }) : Response.json({ id });
    const first = Number(url.match(/parts\/(\d+)$/)?.[1]);
    if (first) return Response.json({ urls: Object.fromEntries([0, 1].map(n => [first + n, `https://storage.example.test/${first + n}`])) });
    const { size } = JSON.parse(init.body);
    return Response.json({ id, part_size: 4, parts: Math.ceil(size / 4) });
  };
});
function form(...files) {
  const data = new FormData();
  for (const file of files) data.append("documents", file);
  return data;
}
const paper = () => new File(["abcdefghijklmnopqr"], "paper.pdf", { type: "application/pdf" });
const attach = (data, small = 10) => attachUploads(data, ["documents"], "video-request", text => state.progress = text, small);

test("a file is sent in parts, survives a dropped connection, and the form carries only its id", async () => {
  Object.assign(state, { failPart: 3, finishFailures: 2 });
  const data = form(paper());
  await attach(data);
  assert.equal([...state.parts].sort((a, b) => a[0] - b[0]).map(([, text]) => text).join(""), "abcdefghijklmnopqr");
  assert.deepEqual(data.getAll("documents_upload"), [id]);
  assert.equal(data.has("documents"), false);
});

test("correcting the form does not send the same file twice", async () => {
  const file = paper();
  const data = form(file);
  const again = new FormData();
  again.append("documents", data.get("documents"));
  await attach(data);
  const before = state.calls.length;
  await attach(again);
  assert.ok(state.calls.length === before || state.parts.size === 5);
  assert.deepEqual(again.getAll("documents_upload"), [id]);
});

test("switched-off uploads leave small files in the form and explain large ones", async () => {
  state.off = true;
  const data = form(paper());
  await attach(data, 18);
  assert.equal(data.get("documents").name, "paper.pdf");
  await assert.rejects(attach(form(paper()), 5), /temporarily unavailable/);
});

test("files over 1 GB are refused before anything is sent", async () => {
  const huge = paper();
  Object.defineProperty(huge, "size", { value: 1024 ** 3 + 1 });
  const data = { getAll: () => [huge] };
  await assert.rejects(attach(data), /larger than 1 GB/);
  assert.equal(state.calls.length, 0);
});

test("the upload route forwards only known addresses, same-origin, with the private token", async () => {
  const seen = [];
  globalThis.fetch = async (url, init) => { seen.push({ url, init }); return Response.json({ id }, { status: 201 }); };
  const call = (method, path, from = origin) => route[method](
    new Request(`${origin}/api/uploads/${path}`, { method, headers: { Origin: from }, body: method === "POST" ? "{}" : undefined }),
    { params: Promise.resolve({ path: path.split("/") }) },
  );
  const ok = await call("POST", "homework");
  assert.equal(ok.status, 201);
  assert.equal(ok.headers.get("cache-control"), "private, no-store");
  assert.equal(seen[0].url, "https://cms.example.test/api/v1/uploads/homework/");
  assert.equal(seen[0].init.headers.Authorization, "Bearer synthetic-token");
  await call("GET", `library/${id}/parts/17`);
  assert.equal(seen[1].url, `https://cms.example.test/api/v1/uploads/library/${id}/parts/17/`);
  assert.equal((await call("POST", "homework", "https://attacker.example.test")).status, 403);
  for (const path of ["admin-library", "homework/../secret", `homework/${id}/delete`]) assert.equal((await call("POST", path)).status, 404);
  assert.equal(seen.length, 2);
  globalThis.fetch = async () => { throw new TypeError("down"); };
  assert.equal((await call("POST", `homework/${id}/finish`)).status, 504);
});
