import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import { stripTypeScriptTypes } from "node:module";
import test from "node:test";

const load = async (path, prefix = "") => {
  const source = await readFile(new URL(path, import.meta.url), "utf8");
  const code = stripTypeScriptTypes(source).replace(/^import .*$/gm, "");
  return import(`data:text/javascript;base64,${Buffer.from(prefix + code).toString("base64")}`);
};
const { courseProgrammes, filterCourses, sorted } = await load("../lib/course-search.ts");

process.env.CMS_API_URL = "http://cms.test/api/v1";
const { getManagedCourse, getManagedCourses } = await load("../lib/cms.ts", `
  const cache = (fn) => fn; const academyBrand = {}; const prepareAnnouncements = (x) => x;
  const courses = [{ slug: "sample" }];
`);

/** A CMS holding `total` courses that sends at most `limit` a page. */
function serveCourses(total, limit, failingPage) {
  globalThis.fetch = async (url) => {
    const params = new URL(url).searchParams;
    const page = Number(params.get("page") ?? 1);
    if (page === failingPage) return new Response("", { status: 503 });
    const size = Math.min(Number(params.get("page_size")), limit);
    const results = Array.from({ length: total }, (_, index) => ({
      slug: `course-${index + 1}`, title: `Course ${index + 1}`, price: "100.00",
    })).slice((page - 1) * size, page * size);
    return Response.json({ count: total, results });
  };
}

test("every published course reaches the website, however many there are", async () => {
  for (const [total, limit] of [[1, 100], [24, 24], [25, 24], [100, 100], [250, 100], [250, 24]]) {
    serveCourses(total, limit);
    const slugs = (await getManagedCourses()).map(({ slug }) => slug);
    assert.deepEqual(slugs, Array.from({ length: total }, (_, index) => `course-${index + 1}`), `${total} courses, ${limit} a page`);
  }
});

test("one page that fails to load does not hide the other courses", async () => {
  serveCourses(250, 100, 2);
  assert.equal((await getManagedCourses()).length, 150);
});

test("a course is only called missing when the CMS says so", async () => {
  globalThis.fetch = async () => new Response("", { status: 404 });
  assert.equal(await getManagedCourse("grade-10"), undefined);
  assert.equal((await getManagedCourse("sample")).slug, "sample");
  globalThis.fetch = async () => new Response("", { status: 503 });
  await assert.rejects(getManagedCourse("grade-10"));
  globalThis.fetch = async () => { throw new Error("too slow"); };
  await assert.rejects(getManagedCourse("grade-10"));
  assert.equal((await getManagedCourse("sample")).slug, "sample");
});

const catalogue = [
  { title: "Algebra", description: "", curriculum: "CAPS / IEB", level: "Grade 10" },
  { title: "Calculus", description: "", curriculum: "CAPS", level: "Grade 12" },
  { title: "TVET algebra", description: "", curriculum: "NC(V)", level: "NCV Level 2" },
  { title: "Linear algebra", description: "", curriculum: "Higher Education", level: "University" },
];
const titles = (choice) => filterCourses(catalogue, { query: "", programme: "All", level: "", ...choice }).map(({ title }) => title);

test("the filters come from the courses themselves", () => {
  assert.deepEqual(sorted(catalogue.flatMap(courseProgrammes)), ["CAPS", "IEB", "TVET", "University"]);
  assert.deepEqual(sorted(["Grade 10", "Grade 9", "Grade 10"]), ["Grade 9", "Grade 10"]);
  assert.deepEqual(titles({ programme: "IEB" }), ["Algebra"]);
  assert.deepEqual(titles({ programme: "TVET" }), ["TVET algebra"]);
  assert.deepEqual(titles({ programme: "CAPS", level: "Grade 12" }), ["Calculus"]);
});

test("search covers the level and matches words in any order", () => {
  assert.deepEqual(titles({ query: "Grade 12" }), ["Calculus"]);
  assert.deepEqual(titles({ query: " algebra  university" }), ["Linear algebra"]);
  assert.deepEqual(titles({ query: "geometry" }), []);
});
