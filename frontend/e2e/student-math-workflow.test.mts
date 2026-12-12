import assert from "node:assert/strict";
import test from "node:test";
import { classJourney, type ActivityWorkflow, type JourneyActivity } from "../lib/math-class-journey.ts";

const timestamp = "2026-12-12T10:01:00Z";
const pending: ActivityWorkflow = {
  writing_at: null, submitted_at: null, submitted_on_time: null,
  photo_id: null, completed_at: null, correction_video_ready: false,
};
const item = (workflow: ActivityWorkflow = pending, changes: Partial<JourneyActivity> = {}): JourneyActivity => ({
  status: "open", started_at: timestamp, earned_marks: null, possible_marks: 5, workflow, ...changes,
});

test("activity journey contains seven steps and asks the student to confirm writing", () => {
  assert.equal(classJourney(null, true).length, 7);
  assert.deepEqual(classJourney(item(), true).slice(0, 2).map(step => step.state), ["done", "current"]);
  const steps = classJourney(item({ ...pending, writing_at: timestamp }), true);
  assert.match(steps[1].message, /You told us/);
  assert.equal(steps[1].state, "done");
  assert.equal(steps[2].state, "current");
});

test("confirmed upload is praised before marking, without showing an invented mark", () => {
  const workflow = { ...pending, submitted_at: timestamp, submitted_on_time: true };
  const steps = classJourney(item(workflow), true, true);
  assert.match(steps[2].message, /received on time/);
  assert.equal(steps[3].state, "current");
  assert.equal(steps[5].state, "optional");
  assert.equal(steps[6].state, "current");
  assert.match(steps[6].message, /Well done on submitting on time/);
});

test("timeout, unverified timing and withdrawn marks never earn on-time completion", () => {
  const expired = classJourney(item(), true, true);
  assert.equal(expired[2].state, "paused");
  assert.doesNotMatch(expired[6].message, /Well done/);
  const unverified = classJourney(item({ ...pending, submitted_at: timestamp }), true);
  assert.match(unverified[2].message, /saved privately/);
  assert.doesNotMatch(unverified[6].message, /Well done/);
  const held = classJourney(item({ ...pending, completed_at: timestamp, correction_video_ready: true },
    { status: "final", earned_marks: 4, corrections_at: timestamp, review: { status: "voided" } }), true);
  assert.ok(held.slice(3).every(step => step.state === "paused"));
  assert.doesNotMatch(held[5].message, /ready in your private library/);
});

test("opened feedback completes on-time work even when the optional video is not ready", () => {
  const done = { ...pending, submitted_at: timestamp, submitted_on_time: true, completed_at: timestamp };
  const result = { status: "final", marked_at: timestamp, corrections_at: timestamp, earned_marks: 3 } as const;
  const steps = classJourney(item(done, result), true);
  assert.equal(steps[6].state, "done");
  assert.equal(steps[5].state, "optional");
  assert.equal(classJourney(item({ ...done, correction_video_ready: true }, result), true)[5].state, "done");
});
