import assert from "node:assert/strict";
import test from "node:test";
import { personnelErrors, personnelToday, readPersonnelValues } from "../lib/tutor-personnel-validation.ts";

const today = "2026-12-10";
function form(fields = {}) {
  const f = new FormData();
  Object.entries(fields).forEach(([name, value]) => f.set(name, value));
  return f;
}

test("contract acceptance needs a real typed signature and explicit consent", () => {
  for (const signature of ["", "    ", "00", "--"]) {
    const result = personnelErrors("contract", form({ signed_name: signature }), today);
    assert.deepEqual(Object.keys(result), ["signed_name", "consent"]);
  }
  const uploaded = new FormData();
  uploaded.set("signed_name", new Blob(["not a typed signature"]), "signature.txt");
  assert.equal(readPersonnelValues(uploaded).signed_name, "");
  assert.match(personnelErrors("contract", uploaded, today).signed_name, /signature/);
  const ready = form({ signed_name: "  Zoë   Ndlovu  ", consent: "on" });
  assert.deepEqual(personnelErrors("contract", ready, today), {});
  assert.equal(readPersonnelValues(ready).signed_name, "Zoë Ndlovu");
});

test("leave and resignation flag only their missing or invalid required fields", () => {
  assert.deepEqual(Object.keys(personnelErrors("leave", form(), today)),
    ["start_date", "end_date", "body", "signed_name", "consent"]);
  assert.deepEqual(Object.keys(personnelErrors("resignation", form(), today)),
    ["start_date", "body", "signed_name", "consent"]);
  const leave = { start_date: "2026-12-11", end_date: "2026-12-10", body: "QA request", signed_name: "QA Tutor", consent: "on" };
  assert.match(personnelErrors("leave", form(leave), today).end_date, /before the start/);
  assert.deepEqual(personnelErrors("leave", form({ ...leave, end_date: "2026-12-12" }), today), {});
  assert.match(personnelErrors("resignation", form({ ...leave, start_date: "2027-02-30" }), today).start_date, /valid effective date/);
  assert.equal(personnelToday(new Date("2026-12-09T22:59:00Z")), today);
});
