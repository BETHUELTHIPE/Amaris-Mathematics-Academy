import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import { fileURLToPath } from "node:url";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { after, test } from "node:test";
import { createServer } from "vite";

const root = fileURLToPath(new URL("..", import.meta.url));
const state = globalThis.__amarisExamPapersTest = { allowed: true, paths: [], scope: { curriculum: "caps", academic_level: "Grade 12" } };
const vite = await createServer({
  root, configFile: false, appType: "custom", esbuild: { jsx: "automatic" }, resolve: { alias: { "@": root } },
  server: { middlewareMode: true, hmr: false, ws: false },
  plugins: [{
    name: "exam-papers-route-fixture",
    enforce: "pre",
    resolveId(id) {
      if (id === "next/link") return "\0exam-papers:next/link";
      if (/\/lib\/student-api(?:\.ts)?$/.test(id)) return "\0exam-papers:student-api";
      if (/\/lib\/auth(?:\.ts)?$/.test(id)) return "\0exam-papers:lib/auth";
      if (/\/components\/site\/student-dashboard-shell(?:\.tsx)?$/.test(id)) return "\0exam-papers:student-dashboard-shell";
    },
    load(id) {
      if (!id.startsWith("\0exam-papers:")) return;
      if (id.endsWith("student-api")) return `export async function getStudentCurriculum() {
        const result = globalThis.__amarisExamPapersTest.scope;
        if (result === undefined) throw new Error("fixture profile outage");
        return result;
      }`;
      if (id.endsWith("lib/auth")) return `export async function requireVerifiedStudent(path) {
        const state = globalThis.__amarisExamPapersTest;
        state.paths.push(path); if (!state.allowed) throw new Error("fixture sign-in required");
      }`;
      if (id.endsWith("student-dashboard-shell")) return `import { createElement } from "react";
        export function StudentDashboardShell({active,title,children}) {
          return createElement("main", {"data-active": active}, createElement("h1", null, title), children);
        }`;
      return 'import { createElement } from "react"; export default function Link({ children, prefetch, ...props }) { return createElement("a", props, children); }';
    },
  }],
});
after(async () => { delete globalThis.__amarisExamPapersTest; await vite.close(); });
const { default: ExamPage, metadata } = await vite.ssrLoadModule("/app/dashboard/exam-papers/page.tsx");
const { DashboardNavigation } = await vite.ssrLoadModule("/components/site/dashboard-navigation.tsx");

test("the overview and navigation both expose the exam-paper page", async () => {
  const overview = await readFile(new URL("../app/dashboard/page.tsx", import.meta.url), "utf8");
  assert.match(overview, /href="\/dashboard\/exam-papers"[\s\S]*?Browse exam papers/);
  const html = renderToStaticMarkup(createElement(DashboardNavigation, { active: "exam-papers" }));
  assert.match(html, /<a\b(?=[^>]*href="\/dashboard\/exam-papers")(?=[^>]*aria-current="page")[^>]*>/);
  assert.match(html, /Past papers &amp; memos/);
});

test("verified students see publisher links for past papers and corresponding memos", async () => {
  state.allowed = true;
  state.paths = [];
  const html = renderToStaticMarkup(await ExamPage());
  assert.deepEqual(state.paths, ["/dashboard/exam-papers"]);
  assert.match(html, /data-active="exam-papers"/);
  assert.match(html, /<h1>Past papers &amp; memos<\/h1>/);
  assert.match(html, /www\.education\.gov\.za\//);
  assert.match(html, /Open question paper/);
  assert.match(html, /Open memorandum/);
  assert.match(html, /target="_blank" rel="noreferrer"/);
  assert.doesNotMatch(html, /www\.siyavula\.com|amazonaws\.com/);
  assert.deepEqual(metadata.robots, { index: false, follow: false });
});

test("the page respects the existing verified-student entry guard", async () => {
  state.allowed = false;
  try { await assert.rejects(ExamPage(), /fixture sign-in required/); }
  finally { state.allowed = true; }
});

test("Grade 10 and NC(V) dashboards do not expose CAPS Grade 12 materials", async () => {
  for (const scope of [{ curriculum: "caps", academic_level: "Grade 10" }, { curriculum: "ncv", academic_level: "NCV Level 3" }]) {
    state.scope = scope;
    const html = renderToStaticMarkup(await ExamPage());
    assert.match(html, new RegExp(scope.academic_level));
    assert.doesNotMatch(html, /education\.gov\.za|Open question paper|Grade 12/);
  }
});

test("missing profile links to completion but an outage never offers reassignment", async () => {
  state.scope = null;
  const unassigned = renderToStaticMarkup(await ExamPage());
  assert.match(unassigned, /dashboard\/learning-profile/);
  assert.doesNotMatch(unassigned, /education\.gov\.za/);
  state.scope = undefined;
  const unavailable = renderToStaticMarkup(await ExamPage());
  assert.match(unavailable, /temporarily unavailable/);
  assert.doesNotMatch(unavailable, /education\.gov\.za|dashboard\/learning-profile/);
});
