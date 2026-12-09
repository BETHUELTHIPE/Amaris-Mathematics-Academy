import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import test from "node:test";

const source = path => readFile(new URL(path, import.meta.url), "utf8");

test("tutor requested video is bound to the selected request, separate from course uploads", async () => {
  const [dashboard, component, bff] = await Promise.all([
    source("../app/tutor/dashboard/page.tsx"), source("../components/tutor/requested-videos.tsx"),
    source("../app/api/tutor-videos/route.ts"),
  ]);
  assert.match(dashboard, /<TutorRequestedVideos library=\{assigned\}/);
  assert.match(component, /action: "request-start", request_id: item\.id/);
  assert.match(component, /action: "request-finish", request_id: item\.id/);
  assert.match(component, /sendS3\(upload\.url, upload\.headers, file/);
  assert.match(bff, /tutor\/requested-videos\//);
  assert.match(bff, /request_id: body\.request_id, ticket: body\.ticket/);
  assert.match(bff, /request\.headers\.get\("origin"\)/);
});

test("requested video proxy keeps private authentication and forwards valid byte ranges", async () => {
  const [route, client] = await Promise.all([
    source("../app/request-a-video/video/route.ts"), source("../lib/student-api.ts"),
  ]);
  assert.match(route, /getStudentIdentity\(\)/);
  assert.match(route, /streamStudentRequestedVideo\(reference, range\)/);
  assert.match(route, /headers\.set\("Content-Range", contentRange\)/);
  assert.match(route, /"Cache-Control": "private, no-store"/);
  assert.match(client, /\{ Range: range \}/);
});
