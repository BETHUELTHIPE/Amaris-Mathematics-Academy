import assert from "node:assert/strict";
import fs from "node:fs";
import test from "node:test";

const read = (path) => fs.readFileSync(new URL(`../${path}`, import.meta.url), "utf8");

test("a student joins the class from the dashboard with the link Django allows", () => {
  const classes = read("components/site/student-live-classes.tsx");
  assert.match(read("app/dashboard/page.tsx"), /<StudentLiveClasses \/>/);
  assert.match(classes, /item\.zoom_join_url && \(/);
  assert.match(classes, /Join Zoom class/);
  assert.match(classes, /getStudentUpcomingClasses\(\)\.catch\(\(\) => null\)/);
});

test("a tutor can replace the link, and an old link is never filled in for a new class", () => {
  const page = read("app/tutor/dashboard/page.tsx");
  assert.match(page, /booking\.zoom_link_editable && \(/);
  assert.match(page, /action=\{changeZoomLinkAction\}/);
  assert.doesNotMatch(page, /last_zoom_join_url/);
});

test("the link field stops other websites before the form is sent", () => {
  const field = read("components/tutor/zoom-link-field.tsx");
  const pattern = new RegExp(`^(?:${field.match(/pattern="([^"]+)"/)[1]})$`, "v");
  assert.match("https://us05web.zoom.us/j/12345678901?pwd=x", pattern);
  assert.match("https://zoom.us/my/tutor", pattern);
  assert.doesNotMatch("https://meet.example.test/abc", pattern);
  assert.doesNotMatch("https://notzoom.us/j/12345678901", pattern);
});
