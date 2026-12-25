import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import test from "node:test";

const read = (path) => readFile(new URL(path, import.meta.url), "utf8");

test("file downloads also accept JSON, otherwise Django answers 406 instead of the file", async () => {
  const api = await read("../lib/student-api.ts");
  assert.match(api, /const PDF_ACCEPT = "application\/pdf, application\/json"/);
  assert.equal(api.match(/Accept: PDF_ACCEPT/g)?.length, 3);
  assert.match(api, /Accept: "video\/mp4, application\/json"/);
  assert.doesNotMatch(api, /Accept: "application\/pdf"/);
});

test("invoice downloads are plain links, never prefetched pages", async () => {
  const orders = await read("../app/dashboard/orders/page.tsx");
  assert.match(orders, /<a href=\{invoiceHref\}/);
  assert.doesNotMatch(orders, /<Link href=\{invoiceHref\}/);
});

test("returning from PayFast shows success only for a server-verified payment", async () => {
  const page = await read("../app/payments/pending/page.tsx");
  assert.match(page, /await getStudentPaymentStatus\(reference\)/);
  // The confirmation is the last thing returned, after every state that is not "paid".
  const confirmed = page.indexOf("Your course is ready.");
  for (const state of ['"signed-out"', "needs_review", '=== "failed"', '=== "cancelled"', '!== "paid"', '"payment-processing"', '"payment-pending"']) {
    const at = page.lastIndexOf(state);
    assert.ok(at > 0 && at < confirmed, state);
  }
});

test("a course the student already has cannot be bought again", async () => {
  const checkout = await read("../app/checkout/[slug]/page.tsx");
  assert.ok(checkout.indexOf("getStudentCourses()") < checkout.indexOf("await createStudentCheckout(slug)"));
  assert.match(await read("../app/courses/[slug]/page.tsx"), /owned \? "Open my course"/);
});

test("a checkout that never started is not reported as a failed PayFast payment", async () => {
  assert.match(await read("../app/payments/failed/page.tsx"), /reason === "checkout-unavailable"/);
  assert.match(await read("../lib/recovery.ts"), /This attempt did not reach PayFast, so it took no payment/);
});

test("an unpaid live class can be paid while its slot is held", async () => {
  const confirmation = await read("../app/book-online-live-class/confirmation/page.tsx");
  assert.match(confirmation, /payment_resumable_until/);
  assert.match(confirmation, /checkout\?resume=/);
  assert.match(await read("../app/book-online-live-class/checkout/page.tsx"), /await resumeStudentLiveClassCheckout\(resume\)/);
  assert.match(await read("../app/payments/cancelled/page.tsx"), /Return to my booking/);
});

test("students see the attendance, score and homework status their tutor recorded", async () => {
  const confirmation = await read("../app/book-online-live-class/confirmation/page.tsx");
  assert.match(confirmation, /Your class record/);
  for (const field of ["attendance", "score", "homework"]) assert.match(confirmation, new RegExp(`homework\\?*\\.${field}`));
});

test("an unpaid video request can be paid later without typing it again", async () => {
  const confirmation = await read("../app/request-a-video/confirmation/page.tsx");
  assert.match(confirmation, /payment_resumable_until/);
  assert.match(confirmation, /\/request-a-video\/checkout\?reference=/);
  const checkout = await read("../app/request-a-video/checkout/page.tsx");
  assert.ok(checkout.indexOf("await requireVerifiedStudent(") < checkout.indexOf("await resumeStudentVideoRequestCheckout(reference)"));
  assert.match(await read("../app/payments/cancelled/page.tsx"), /Return to my request/);
});

test("pages students return to from PayFast look for the confirmation themselves", async () => {
  for (const page of ["payments/pending", "book-online-live-class/confirmation", "request-a-video/confirmation"]) {
    assert.match(await read(`../app/${page}/page.tsx`), /<PaymentStatusRefresh \/>/);
  }
});

test("a payment that failed or is still processing is not shown as closed or unverified", async () => {
  for (const page of ["book-online-live-class/confirmation", "request-a-video/confirmation"]) {
    const source = await read(`../app/${page}/page.tsx`);
    assert.match(source, /failed \? "Your payment did not go through\."/);
    assert.match(source, /processing \? "PayFast is processing your payment\."/);
  }
  assert.match(await read("../app/dashboard/page.tsx"), /<StudentOrderAlerts orders=\{orders\} \/>/);
  assert.match(await read("../components/site/payment-status-refresh.tsx"), /role="status"/);
});

test("a refund is shown on every order page and in the order history", async () => {
  for (const page of ["book-online-live-class/confirmation", "request-a-video/confirmation"]) {
    assert.match(await read(`../app/${page}/page.tsx`), /refunded \? "Your payment was refunded\."/);
  }
  const pending = await read("../app/payments/pending/page.tsx");
  assert.ok(pending.indexOf("refunded_amount") < pending.indexOf('status === "failed"'));
  assert.match(await read("../app/dashboard/orders/page.tsx"), /order\.refunded_amount/);
});
