import assert from "node:assert/strict";
import { setTimeout as pause } from "node:timers/promises";
import { randomUUID } from "node:crypto";
import { chromium } from "playwright";

const site = "http://localhost:3000";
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
  await form.locator('input[name="email"]').fill(email);
  await form.locator('input[name="password"]').fill(password);
  await form.getByRole("button", {name:"Log in securely", exact:true}).click();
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
