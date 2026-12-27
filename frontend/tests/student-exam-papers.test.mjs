import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import { fileURLToPath } from "node:url";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { after, test } from "node:test";
import { createServer } from "vite";

const root = fileURLToPath(new URL("..", import.meta.url));
const state = globalThis.__amarisExamPapersTest = { allowed: true, paths: [], scope: { curriculum: "caps", academic_level: "Grade 12" } };
const vite = await createServer({ cacheDir: `node_modules/.vite/test-${process.pid}`,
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
      if (id.endsWith("student-api")) return `export const isSchoolTeacher = async () => false;
export async function getStudentCurriculum() {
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

async function renderFor(curriculum, academic_level) {
  state.scope = { curriculum, academic_level };
  try { return renderToStaticMarkup(await ExamPage()); }
  finally { state.scope = { curriculum: "caps", academic_level: "Grade 12" }; }
}

test("every listed sitting has Paper 1 and 2 with memos in both languages, on DBE only", async () => {
  const { examPapersFor } = await vite.ssrLoadModule("/lib/exam-papers.ts");
  // DBE's own page serves the wrong file for these, so they are left out.
  const missing = new Set([
    "Grade 12 November 2023 Mathematical Literacy Afrikaans 2 question",
    "Grade 12 November 2022 Mathematical Literacy English 2 memo",
    "Grade 12 November 2022 Mathematical Literacy Afrikaans 2 memo",
    "Grade 10 Common paper 2018 Mathematics Afrikaans 1 question",
  ]);
  const expected = { "Grade 10": 4, "Grade 11": 4, "Grade 12": 24 };
  for (const [academic_level, count] of Object.entries(expected)) {
    const { sessions } = examPapersFor({ curriculum: "caps", academic_level });
    assert.equal(sessions.length, count, academic_level);
    for (const session of sessions) {
      const label = `${academic_level} ${session.sitting} ${session.year}`;
      const subjects = academic_level === "Grade 12" ? ["Mathematics", "Mathematical Literacy"] : ["Mathematics"];
      for (const subject of subjects) for (const language of ["English", "Afrikaans"]) for (const number of [1, 2]) {
        const paper = session.papers.find(row => row.subject === subject && row.language === language && row.paper === number);
        for (const kind of ["question", "memo"]) {
          const name = `${label} ${subject} ${language} ${number} ${kind}`;
          assert.equal(Boolean(paper?.[kind]), !missing.has(name), name);
        }
        for (const url of [paper.question, paper.memo, paper.insert]) if (url) assert.equal(new URL(url).origin, "https://www.education.gov.za");
      }
    }
  }
});

test("students only see papers for their own curriculum and level", async () => {
  const grade10 = await renderFor("caps", "Grade 10");
  assert.match(grade10, /Common paper 2018/);
  assert.doesNotMatch(grade10, /November 2025|Mathematical Literacy|ieb\.co\.za/);
  const ieb = await renderFor("ieb", "Grade 12");
  assert.match(ieb, /www\.ieb\.co\.za/);
  assert.doesNotMatch(ieb, /education\.gov\.za/);
  const ncv = await renderFor("ncv", "NCV Level 3");
  assert.match(ncv, /www\.dhet\.gov\.za/);
  assert.doesNotMatch(ncv, /education\.gov\.za|ieb\.co\.za/);
  for (const scope of [["caps", "Grade 7"], ["ieb", "Grade 11"], ["university", "University"]]) {
    const html = await renderFor(...scope);
    assert.match(html, /No official exam papers or memos are published/);
    assert.doesNotMatch(html, /target="_blank"/);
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
