import assert from "node:assert/strict";
import fs from "node:fs";
import test from "node:test";

const read = (path) => fs.readFileSync(new URL(`../${path}`, import.meta.url), "utf8");
const page = read("app/book-online-live-class/page.tsx");
const form = read("app/book-online-live-class/live-class-request-form.tsx");
const action = read("app/book-online-live-class/actions.ts");

test("a student is never stopped because no tutor published a time", () => {
  assert.doesNotMatch(page, /No open tutor slot/);
  assert.match(page, /<LiveClassRequestForm/);
  // Published times are an extra choice, not a condition for booking.
  assert.match(page, /readyForSlot && tutors !== null && matchingSlots\.length > 0/);
});

test("every half hour of the day and night can be chosen, in South African time", () => {
  assert.match(form, /length: 48/);
  assert.match(form, /label="Day"/);
  assert.match(form, /label="Night"/);
  assert.match(action, /:00\+02:00/);
});

test("a busy tutor leads to free times and free tutors, and keeps the student's choices", () => {
  assert.match(form, /name="pick_time"/);
  assert.match(form, /name="pick_tutor"/);
  assert.match(form, /role="alert"/);
  assert.match(form, /event\.preventDefault\(\)/);
});

test("tutors accept with a Zoom link or decline with a required reason", () => {
  const requests = read("components/tutor/booking-requests.tsx");
  assert.match(requests, /<ZoomLinkField \/>/);
  assert.match(read("components/tutor/zoom-link-field.tsx"), /name="zoom_join_url" type="url" required/);
  assert.match(requests, /<select name="reason" required/);
  assert.match(read("app/book-online-live-class/confirmation/page.tsx"), /booking\.decline_reason/);
});

test("a student agrees to being recorded in both ways of booking, and only when classes are recorded", () => {
  const agreement = read("components/site/recording-agreement.tsx");
  assert.match(agreement, /type="checkbox" name="recording" value="agreed" required/);
  assert.match(agreement, /parent or guardian agrees/);
  assert.match(form, /props\.recorded && .*<RecordingAgreement \/>/);
  assert.match(page, /recorded && <RecordingAgreement \/>/);
  assert.match(action, /recording_agreed: form\.get\("recording"\) === "agreed"/);
  assert.match(read("app/book-online-live-class/checkout/page.tsx"), /value\(params\.recording\) === "agreed"/);
});

test("class videos open only through the signed-in student or tutor", () => {
  const route = read("app/api/class-recordings/[reference]/[[...id]]/route.ts");
  assert.match(route, /openStudentClassRecording/);
  assert.match(route, /searchParams\.get\("role"\) === "tutor"/);
  assert.match(route, /headers\.get\("origin"\) !== new URL\(getSiteUrl\(\)\)\.origin/);
  assert.match(route, /endsWith\("\.amazonaws\.com"\)/);
});
