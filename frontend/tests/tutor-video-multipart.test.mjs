import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import test from "node:test";

const read = name => readFile(new URL(name, import.meta.url), "utf8");

test("course and assigned request use multipart only on larger private S3 files", async () => {
  const [course, requested] = await Promise.all([
    read("../components/tutor/lesson-videos.tsx"), read("../components/tutor/requested-videos.tsx"),
  ]);
  assert.match(course, /provider === "s3" && file\.size >= MULTIPART_THRESHOLD/);
  assert.match(course, /await sendVimeo/);
  assert.match(course, /await sendS3/);
  assert.match(requested, /request_id: item\.id/);
  assert.match(requested, /file\.size >= MULTIPART_THRESHOLD/);
  assert.match(requested, /await sendS3/);
  for (const file of [course, requested]) assert.match(file, /await multipart\.cancel\(\)/);
});

test("multipart transport slices at most three concurrent parts and does not use browser ETags", async () => {
  const [transport, route] = await Promise.all([
    read("../components/tutor/use-tutor-video-multipart.ts"), read("../app/api/tutor-videos/route.ts"),
  ]);
  assert.match(transport, /start \+= 3/);
  assert.match(transport, /file\.slice\(from,/);
  assert.doesNotMatch(transport, /getResponseHeader|\.arrayBuffer\(/);
  assert.match(transport, /retry < 3/);
  assert.match(transport, /active\.current\?\.abort\(\)/);
  assert.match(route, /operation === "complete" \? 120_000/);
});
