import test from "node:test";
import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { existsSync, readFileSync } from "node:fs";
import { silentClip } from "../lib/voice-player.ts";

const url = (path) => new URL(`../${path}`, import.meta.url);
const read = (path) => readFileSync(url(path), "utf8");
const lessons = JSON.parse(read("lib/ai-guide-lessons.json"));
const { recordings } = JSON.parse(read("lib/ai-guide-recordings.json"));

test("every guide step has a recording of its current words", () => {
  assert.equal(new Set(lessons.map((lesson) => lesson.id)).size, lessons.length);
  assert.deepEqual(Object.keys(recordings).sort(), lessons.map((lesson) => lesson.id).sort());
  for (const { id, spoken } of lessons) {
    const words = createHash("sha256").update(spoken).digest("hex");
    assert.equal(recordings[id], words, `${id}: run voice/record_guide.py again`);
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
  assert.match(component, /JSON\.stringify\(\{ request_id: turn\.id, part \}\)/);
});
