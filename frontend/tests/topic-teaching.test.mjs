import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import { fileURLToPath } from "node:url";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { after, beforeEach, test } from "node:test";
import { createServer } from "vite";

const root = fileURLToPath(new URL("..", import.meta.url));
const state = globalThis.__topicTeachingTest = { token: null, calls: [] };
const vite = await createServer({
  root, configFile: false, appType: "custom", esbuild: { jsx: "automatic" },
  resolve: { alias: { "@": root } }, server: { middlewareMode: true, hmr: false, ws: false },
  plugins: [{
    name: "topic-teaching-fixtures",
    enforce: "pre",
    resolveId(id) {
      for (const file of ["auth", "library-http", "library-api", "student-api"]) {
        if (id.endsWith(`/lib/${file}`) || id.endsWith(`/lib/${file}.ts`)) return `\0topic-teach:${file}`;
      }
    },
    load(id) {
      if (!id.startsWith("\0topic-teach:")) return;
      if (id.endsWith(":auth")) return "export async function getVerifiedStudentRequestToken() {return globalThis.__topicTeachingTest.token}";
      if (id.endsWith(":library-http")) return "export async function boundedBody(request) {return request.blob()}";
      if (id.endsWith(":library-api")) return "export class LibraryError extends Error { constructor(message, status) {super(message); this.status=status} }";
      return `export async function requestStudentMathTopic(id, method, body, token) {
        globalThis.__topicTeachingTest.calls.push({id,method,body: body ? JSON.parse(await body.text()) : null,token});
        return Response.json({generation_id:"00000000-0000-4000-8000-000000000001",stage:"queued"}, {status:method==="POST"?201:200});
      }`;
    },
  }],
});
after(async () => { delete globalThis.__topicTeachingTest; await vite.close(); });
beforeEach(() => { state.calls = []; state.token = null; });
const route = await vite.ssrLoadModule("/app/dashboard/ai-math-tutor/topics/[[...parts]]/route.ts");
const { TopicTeachingPanel } = await vite.ssrLoadModule("/components/site/topic-teaching-panel.tsx");
const page = "https://school.example.test/dashboard/ai-math-tutor/topics";
const form = {grade: 10, curriculum:"caps", subject:"mathematics", topic:"Number Patterns", language:"en", lesson_kind:"teach"};
function post(origin) {
  return new Request(page, { method:"POST", headers:{"origin":origin, "content-type":"application/json"}, body:JSON.stringify(form) });
}

test("the verified teach request preserves curriculum, grade, topic and ownership token", async () => {
  state.token = "fixture-student-token";
  const response = await route.POST(post("https://school.example.test"), {params:Promise.resolve({})});
  assert.equal(response.status, 201);
  assert.equal(response.headers.get("cache-control"), "private, no-store");
  assert.deepEqual(state.calls, [{id:"", method:"POST", body: form, token:"fixture-student-token"}]);
});

test("cross-site requests, signed-out requests and unsafe IDs do not reach Django", async () => {
  assert.equal((await route.POST(post("https://elsewhere.example.test"), {params:Promise.resolve({})})).status, 403);
  assert.equal((await route.POST(post("https://school.example.test"), {params:Promise.resolve({})})).status, 401);
  assert.equal((await route.GET(new Request(page), {params:Promise.resolve({parts:["..","private"]})})).status, 404);
  assert.equal(state.calls.length, 0);
});

test("the dashboard control uses its current grade/topic and clearly states the cap", async () => {
  const html = renderToStaticMarkup(createElement(TopicTeachingPanel, {
    initialGrade:"grade-10", initialTopic:"Number Patterns", onWatch() {},
  }));
  assert.match(html, /Teach me this topic/);
  assert.match(html, /at most 15 minutes/);
  assert.match(html, /Number Patterns/);
  assert.match(html, /value="10" selected=""/);
  assert.match(html, /Create a topic lesson/);
  const surface = await readFile(new URL("../components/site/math-tutor-workspace.tsx", import.meta.url), "utf8");
  assert.match(surface, /canTeach && <TopicTeachingPanel initialGrade=\{grade\} initialTopic=\{topic\}/);
});

