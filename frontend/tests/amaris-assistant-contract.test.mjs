import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import test from "node:test";

const home = await readFile(new URL("../app/page.tsx", import.meta.url), "utf8");
const component = await readFile(
  new URL("../components/site/amaris-assistant.tsx", import.meta.url),
  "utf8",
);
const launcher = await readFile(
  new URL("../components/site/amaris-assistant-launcher.tsx", import.meta.url),
  "utf8",
);
const route = await readFile(new URL("../app/api/assistant/route.ts", import.meta.url), "utf8");

test("homepage surfaces Amaris Assistant without loading the full client on first paint", () => {
  assert.match(home, /<AmarisAssistantLauncher\s*\/>/);
  assert.match(home, /components\/site\/amaris-assistant-launcher/);
  assert.match(launcher, /import\("\.\/amaris-assistant"\)/);
  assert.match(launcher, /<Assistant initialOpen\s*\/>/);
});

test("assistant requires the user to choose chat or voice mode", () => {
  assert.match(component, /type AssistantMode = "chat" \| "voice"/);
  assert.match(component, /How would you like to use Amaris Assistant\?/);
  assert.match(component, /Chat assistant/);
  assert.match(component, /Voice assistant/);
  assert.match(component, /Choose assistant mode/);
  assert.match(component, /Change mode/);
});

test("voice mode uses browser speech input and reads the GPT answer aloud", () => {
  assert.match(component, /SpeechRecognition/);
  assert.match(component, /webkitSpeechRecognition/);
  assert.match(component, /speechSynthesis\.speak/);
  assert.match(component, /SpeechSynthesisUtterance/);
  assert.match(component, /hear the GPT response/);
  assert.match(component, /role="alert"/);
});

test("assistant UI warns clients not to send secrets", () => {
  assert.match(component, /Do not send passwords, card details, OTPs, or other secrets\./);
  assert.match(component, /Do not speak passwords, card details, OTPs, or other secrets\./);
  assert.match(component, /Answers from website information only/);
});

test("assistant proxy keeps OpenAI credentials off the browser", () => {
  assert.match(route, /CMS_API_URL/);
  assert.match(route, /\/assistant\//);
  assert.doesNotMatch(route, /OPENAI_API_KEY/);
  assert.doesNotMatch(component, /OPENAI_API_KEY/);
  assert.match(route, /cache:\s*"no-store"/);
});

test("assistant history and messages share the verified, server-only account gate", () => {
  assert.match(route, /getVerifiedStudentAccessToken/);
  assert.match(route, /Authorization: .*Bearer/);
  assert.match(route, /private, no-store/);
  assert.match(route, /request.headers.get\("origin"\) !== url.origin/);
  assert.match(route, /redirect: "manual"/);
  assert.doesNotMatch(route, /publishedAnswer/);
});

test("both modes require onboarding and the server supplies saved turns", () => {
  assert.match(component, /profile && !profile.ready/);
  assert.match(component, /!profile\?\.ready/);
  assert.match(component, /chatMessages\(data.turns\)/);
  assert.match(component, /request_id: request.current.key/);
  assert.match(component, /Load older messages/);
  assert.doesNotMatch(component, /localStorage|sessionStorage/);
});
