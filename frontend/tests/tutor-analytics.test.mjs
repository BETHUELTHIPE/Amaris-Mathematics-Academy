import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import test from "node:test";
import {
  dayLabel, deliveredCount, deliveryRate, formatHours, formatPercent, hasActivity, monthLabel, parseWeeks,
} from "../lib/tutor-analytics.ts";

test("week ranges accept only the offered options", () => {
  assert.equal(parseWeeks(undefined), 12);
  assert.equal(parseWeeks("26"), 26);
  assert.equal(parseWeeks(["8", "52"]), 8);
  for (const bad of ["0", "5", "abc", "-4", "1000", ""]) assert.equal(parseWeeks(bad), 12);
});

test("hours, percentages and dates format predictably", () => {
  assert.equal(formatHours(0), "0 h");
  assert.equal(formatHours(2.5), "2.5 h");
  assert.equal(formatHours(3.04), "3 h");
  assert.equal(formatPercent(null), "\u2014");
  assert.equal(formatPercent(66.7), "66.7%");
  assert.equal(formatPercent(100), "100%");
  assert.equal(dayLabel("2026-11-30"), "30 Nov");
  assert.equal(monthLabel("2026-01"), "Jan");
});

test("delivery rate counts delivered sessions against paid cancellations", () => {
  assert.equal(deliveredCount({ completed: 2, awaiting: 1, cancelled: 5 }), 3);
  assert.equal(deliveryRate({ completed: 2, awaiting: 1, cancelled: 1 }), 75);
  assert.equal(deliveryRate({ completed: 1, awaiting: 1, cancelled: 1 }), 66.7);
  assert.equal(deliveryRate({ completed: 0, awaiting: 0, cancelled: 0 }), null);
});

test("an account with no paid sessions is recognised as empty", () => {
  const empty = { overview: { sessions_delivered: 0, sessions_upcoming: 0, sessions_cancelled: 0 } };
  assert.equal(hasActivity(empty), false);
  assert.equal(hasActivity({ overview: { ...empty.overview, sessions_upcoming: 1 } }), true);
});

test("the analytics page authorizes the tutor before any private fetch and is never indexed", async () => {
  const page = await readFile(new URL("../app/tutor/dashboard/analytics/page.tsx", import.meta.url), "utf8");
  assert.match(page, /robots: \{ index: false, follow: false \}/);
  assert.match(page, /export const dynamic = "force-dynamic"/);
  const identity = page.indexOf("getStudentIdentity()");
  const verified = page.indexOf("identity.emailVerified");
  const fetch = page.indexOf("await getTutorAnalytics(");
  assert.ok(identity > 0 && identity < verified && verified < fetch, "identity and email checks must precede the fetch");
  assert.match(page, /redirect\("\/tutor\/login"\)/);
});

test("the dashboard links to analytics and the client calls the tutor-only endpoint", async () => {
  const dashboard = await readFile(new URL("../app/tutor/dashboard/page.tsx", import.meta.url), "utf8");
  assert.match(dashboard, /href="\/tutor\/dashboard\/analytics"/);
  const api = await readFile(new URL("../lib/tutor-api.ts", import.meta.url), "utf8");
  assert.match(api, /\/tutor\/analytics\/\?weeks=/);
});

test("each chart has an accessible table alternative and the tabs follow the ARIA tab pattern", async () => {
  const view = await readFile(new URL("../components/tutor/analytics-dashboard.tsx", import.meta.url), "utf8");
  for (const role of ['role="tablist"', 'role="tab"', 'role="tabpanel"', "aria-selected", "ArrowRight", "ArrowLeft"]) {
    assert.ok(view.includes(role), `missing ${role}`);
  }
  assert.ok((view.match(/<DataTable /g) ?? []).length >= 5, "every chart needs a table alternative (one tag renders twice in a loop)");
  assert.match(view, /Individual student presence|data\.note/);
});
