import assert from "node:assert/strict";
import { setTimeout as pause } from "node:timers/promises";
import { randomUUID } from "node:crypto";
import { chromium } from "playwright";

const site = "http://localhost:3000";
const api = "http://127.0.0.1:8000/api/v1";
const mail = "http://127.0.0.1:54324";
const email = "student-" + randomUUID().slice(0, 8) + "@example.test";
const initial = "Synthetic-QA!31-original";
const replacement = "Synthetic-QA!58-replacement";
const input = (page, name) => page.locator('input[name="' + name + '"]');
const submit = (page, name) => page.getByRole("button", { name, exact: true }).click();
const path = (page, expected) => page.waitForURL(url => url.origin === site && url.pathname === expected);

async function receiveCode(previousIds = new Set()) {
  for (let attempt = 0; attempt < 35; attempt++) {
    const messages = await (await fetch(mail + "/api/v1/messages")).json();
    const message = messages.messages.find(item => !previousIds.has(item.ID) && item.To.some(recipient => recipient.Address === email));
    if (message) {
      const body = await (await fetch(mail + "/api/v1/message/" + message.ID)).json();
      const text = [body.Text, body.HTML?.replace(/<[^>]*>/g, " ")].filter(Boolean).join(" ");
      assert.match(text, /Amaris Mathematics Academy/, "The email must use the academy letterhead.");
      const code = text.match(/(?<!\d)\d{6}(?!\d)/);
      assert(code, "The real test email did not contain a six-digit code.");
      return { code: code[0], id: message.ID };
    }
    await pause(1000);
  }
  throw new Error("No real Supabase email reached the isolated inbox.");
}

async function chooseFirst(page, name) {
  const select = page.locator('select[name="' + name + '"]');
  const option = select.locator('option:not([value=""]):not([disabled])').first();
  await option.waitFor({ state: "attached" });
  await select.selectOption(await option.getAttribute("value"));
}

async function signIn(page, password) {
  await page.goto(site + "/login?next=%2Fdashboard");
  const form = page.locator("form").filter({ has: input(page, "password") });
  assert.equal(await page.getByRole("button", {name:"Sign in with Google"}).count(), 0);
  await form.locator('input[name="email"]').fill(email);
  await form.locator('input[name="password"]').fill(password);
  await form.getByRole("button", {name:"Log in securely", exact:true}).click();
}


async function testUnpaidCheckouts() {
  const tokenReply = await fetch("http://127.0.0.1:54321/auth/v1/token?grant_type=password", {
    method: "POST",
    headers: { apikey: process.env.SUPABASE_PUBLISHABLE_KEY, "Content-Type": "application/json" },
    body: JSON.stringify({ email, password: initial }),
  });
  assert.equal(tokenReply.status, 200, "A verified password login must issue a session.");
  const { access_token: token } = await tokenReply.json();
  assert(token, "The local Auth service must return a real token.");

  const call = (route, init) => fetch(api + route, {
    ...init,
    headers: { Authorization: "Bearer " + token, ...init?.headers },
  });
  const post = (route, payload) => call(route, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  const checkout = async (request, expectedAmount, label) => {
    const reply = await request;
    assert.equal(reply.status, 201, label + " did not create a checkout.");
    const session = await reply.json();
    assert.equal(new URL(session.gateway_url).origin, "https://sandbox.payfast.co.za");
    assert.equal(session.fields.amount, expectedAmount);
    assert.match(session.status, /^pending/);
    return session;
  };

  const course = await checkout(post("/student/checkout/", {
    course_slug: "isolated-student-mathematics",
    idempotency_key: "isolated-course-checkout",
  }), "950.00", "Course");
  const payment = await call("/student/payments/" + course.payment_reference + "/");
  assert.equal(payment.status, 200);
  assert.equal((await payment.json()).status, "pending");
  const lesson = await call("/student/lessons/isolated-student-mathematics/algebra/");
  assert([403, 404].includes(lesson.status), "An unpaid lesson must not open.");
  const invoice = await call("/student/orders/" + course.payment_reference + "/invoice/");
  assert([403, 404].includes(invoice.status), "An unpaid invoice must not be downloadable.");

  const availability = await fetch(api + "/live-classes/slots/");
  assert.equal(availability.status, 200);
  const slots = await availability.json();
  assert.equal(slots.length, 1);
  assert.equal(slots[0].price, "250.00");
  assert(!("zoom_join_url" in slots[0]), "Public availability must not include Zoom links.");
  const booked = await checkout(post("/student/live-classes/checkout/", {
    slot_id: slots[0].id,
    topic: "Synthetic algebra revision",
    idempotency_key: "isolated-booking-checkout",
  }), "250.00", "Live class");
  assert(!booked.booking.zoom_join_url, "Pending checkout must not expose a Zoom link.");

  const form = new FormData();
  for (const [name, value] of Object.entries({
    programme: "caps", subject: "mathematics", level: "Grade 12",
    topic: "Synthetic algebra lesson", request_type: "chapter_topic",
    preferred_duration_minutes: "60", idempotency_key: "isolated-video-checkout",
  })) form.set(name, value);
  const video = await checkout(call("/student/video-requests/checkout/", {
    method: "POST",
    body: form,
  }), "450.00", "Video request");
  const videoFile = await call("/student/video-requests/" + video.request_reference + "/video/");
  assert([403, 404].includes(videoFile.status), "An unpaid requested video must stay private.");
  console.log("PASS: a verified student created correctly priced course, booking and video checkouts, with unpaid access blocked.");
}

async function main() {
  const browser = await chromium.launch({ executablePath: process.env.CHROME, args: ["--no-sandbox"] });
  try {
    const page = await browser.newPage({ viewport: { width: 390, height: 844 } });
    page.setDefaultTimeout(18000);
    await page.goto(site + "/register");
    for (const [name, value] of Object.entries({
      firstName:"Synthetic",lastName:"Tester",email,mobile:"0712345678",
      institution:"Isolated acceptance",password:initial,confirmPassword:initial,
    })) await input(page, name).fill(value);
    await page.locator('select[name="country"]').selectOption("ZA");
    await chooseFirst(page, "province");
    await chooseFirst(page, "city");
    await page.locator('select[name="academicLevel"]').selectOption({label:"Grade 12"});
    await page.locator('input[name="terms"]').check();
    await submit(page,"Create student profile");
    await path(page,"/verify-email");
    const signup = await receiveCode();
    console.log("PASS: the actual signup form sent a six-digit code to the isolated test inbox.");

    const anonymous = await browser.newPage();
    await anonymous.goto(site + "/dashboard");
    await path(anonymous,"/login");
    await signIn(anonymous,initial);
    await anonymous.getByText(/verify your email|verify your account|email.*not.*confirm/i).first().waitFor({timeout:12000});
    assert.notEqual(new URL(anonymous.url()).pathname,"/dashboard");
    await anonymous.close();
    console.log("PASS: an unverified account does not reach a private dashboard.");

    await input(page,"token").fill(signup.code);
    await submit(page,"Verify email");
    await path(page,"/dashboard");
    await page.getByRole("heading",{name:"My learning workflows"}).waitFor();
    assert.equal(await page.getByText(/temporarily unavailable/i).count(),0);
    for (const screen of ["/dashboard/orders","/dashboard/notifications","/dashboard/library","/book-online-live-class","/request-a-video"]) {
      const reply = await page.goto(site+screen,{waitUntil:"domcontentloaded"});
      assert.equal(reply.status(),200);
      assert.equal(new URL(page.url()).pathname,screen);
      await page.locator("main h1").first().waitFor();
      assert.equal(await page.locator("main").getByText(/temporarily unavailable/i).count(),0);
      assert(await page.evaluate(()=>Math.max(document.body.scrollWidth,document.documentElement.scrollWidth)<=innerWidth+2));
      console.log("PASS real authenticated local browser:",screen);
    }
    await testUnpaidCheckouts();
    await page.reload();
    await page.goto(site + "/dashboard/orders");
    await page.getByRole("heading", { name: "Order history" }).waitFor();
    assert.equal(await page.getByRole("link", { name: "Download invoice" }).count(), 0);
    await page.close();

    const login = await browser.newPage();
    await login.goto(site + "/login");
    const codeForm = login.locator("form").filter({has:login.getByRole("button",{name:"Email me a six-digit code"})});
    await codeForm.locator('input[name="email"]').fill(email);
    await codeForm.getByRole("button",{name:"Email me a six-digit code"}).click();
    await path(login,"/login/code");
    const signInCode = await receiveCode(new Set([signup.id]));
    await input(login,"token").fill(signInCode.code);
    await submit(login,"Verify code and log in");
    await path(login,"/dashboard");
    console.log("PASS: the passwordless email code created a fresh authenticated browser session.");
    await login.close();

    // Auth imposes a minimum interval between successive messages to the same address.
    await pause(2_000);
    const reset = await browser.newPage();
    await reset.goto(site + "/forgot-password");
    await input(reset,"email").fill(email);
    await submit(reset,"Send reset link");
    await reset.waitForURL("**/forgot-password?sent=1");
    const recovery = await receiveCode(new Set([signup.id,signInCode.id]));
    await reset.goto(site + "/reset-password/verify");
    await input(reset,"email").fill(email);
    await input(reset,"token").fill(recovery.code);
    await submit(reset,"Verify code and reset password");
    await path(reset,"/reset-password");
    await input(reset,"password").fill(replacement);
    await input(reset,"confirmPassword").fill(replacement);
    await submit(reset,"Update password");
    await path(reset,"/login");
    await signIn(reset,initial);
    await reset.getByRole("alert").first().waitFor({timeout:12000});
    assert.equal(new URL(reset.url()).pathname,"/login");
    await signIn(reset,replacement);
    await path(reset,"/dashboard");
    console.log("PASS: password recovery replaced the old password and the new password opens the student dashboard.");
  } finally {
    await browser.close();
  }
}

main().catch(error => {
  console.error(error.name + ": " + error.message
    .replaceAll(email,"[test email]")
    .replaceAll(initial,"[test password]")
    .replaceAll(replacement,"[test password]")
    .replace(/\b\d{6}\b/g,"[code]"));
  process.exitCode = 1;
});
