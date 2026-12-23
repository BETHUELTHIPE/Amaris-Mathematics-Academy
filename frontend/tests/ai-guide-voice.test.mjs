import test from "node:test";
import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { existsSync, readFileSync } from "node:fs";
import { silentClip } from "../lib/voice-player.ts";

const url = (path) => new URL(`../${path}`, import.meta.url);
const read = (path) => readFileSync(url(path), "utf8");
const lessons = JSON.parse(read("lib/ai-guide-lessons.json"));
const { recordings } = JSON.parse(read("lib/ai-guide-recordings.json"));

test("every recording in use says the current words of its step", () => {
  assert.equal(new Set(lessons.map((lesson) => lesson.id)).size, lessons.length);
  // The device voice reads a step that has no recording.
  for (const id of Object.keys(recordings)) {
    const { spoken } = lessons.find((lesson) => lesson.id === id);
    const words = createHash("sha256").update(spoken).digest("hex");
    assert.equal(recordings[id], words, `${id}: run scripts/record_ai_guide_voice.py again`);
    assert.ok(existsSync(url(`public/ai-guide/${id}.mp3`)), id);
  }
});

test("the clip that allows sound on phones is a valid silent WAV", async () => {
  const bytes = Buffer.from(await silentClip().arrayBuffer());
  assert.equal(bytes.toString("latin1", 0, 4) + bytes.toString("latin1", 8, 16), "RIFFWAVEfmt ");
  assert.equal(bytes.readUInt32LE(4), bytes.length - 8);
  assert.ok(bytes.subarray(44).every((sample) => sample === 128));
});

test("the website lets its own pages use the microphone", () => {
  assert.match(read("worker/index.ts"), /microphone=\(self\)/);
});

test("spoken answers are fetched by saved turn, never by text", () => {
  const component = read("components/site/amaris-assistant.tsx");
  assert.match(component, /action=speech/);
  assert.match(component, /JSON\.stringify\(\{ request_id: turn\.id \}\)/);
});
