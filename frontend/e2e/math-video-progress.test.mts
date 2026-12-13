import assert from "node:assert/strict";
import test from "node:test";
import { isVideoBusy, ownedActivityProgress, serverCorrectionProgress, videoProgressCopy,
  videoWaitLimitMs, waitWithAbort } from "../lib/math-video-progress.ts";

const own = "cabe1888-5b97-4ad5-bb4b-6609f382ffe1";
const other = "2a16346d-2c2b-48ac-b65f-a1cc58cbf2cb";
const asset = "07d68f9b-c4cd-4d3f-a8d6-2df1d25a4b8d";
test("only the selected activity can supply the ready asset", () => {
  const data = { history: [
    { id: other, workflow: { correction_video_status: "ready", correction_video_asset_id: other } },
    { id: own, workflow: { correction_video_status: "verifying", correction_video_asset_id: asset } },
  ] };
  assert.deepEqual(ownedActivityProgress(data, own), { stage: "verifying", assetId: null });
  data.history[1].workflow.correction_video_status = "ready";
  assert.deepEqual(ownedActivityProgress(data, own), { stage: "ready", assetId: asset });
  assert.equal(ownedActivityProgress({ history: [data.history[0]] }, own), null);
  assert.deepEqual(ownedActivityProgress({history: [{id: own, workflow:{correction_video_status:"ready",correction_video_asset_id:"../watch"}}]},own),
    {stage:"ready",assetId:null});
});
test("on-review activity cannot surface a stale ready video", () => {
  const row = { id: own, review: { status: "pending" }, workflow: { correction_video_status: "ready", correction_video_asset_id: asset } };
  assert.equal(ownedActivityProgress({ history: [row] }, own), null);
  row.review.status = "voided";
  assert.equal(ownedActivityProgress({ history: [row] }, own), null);
});
test("legacy reservations and expired uploads are stopped, not spinning", () => {
  for (const stage of ["reserved","upload_pending","expired"]) {
    const result = serverCorrectionProgress({correction_video_status:stage});
    assert.ok(result && !isVideoBusy(result));
    assert.match(videoProgressCopy(result).title,/No finished video confirmed/);
  }
  assert.equal(serverCorrectionProgress({correction_video_status:"unknown"}),null);
  assert.equal(isVideoBusy({stage:"tracking_paused"}),false);
  assert.equal(isVideoBusy({stage:"failed"}),false);
  assert.equal(isVideoBusy({stage:"verifying"}),true);
});
test("an unresponsive media or recorder promise cannot wait beyond cancellation", async () => {
  const c = new AbortController();
  const awaited = waitWithAbort(new Promise<never>(() => undefined),c.signal);
  c.abort(new DOMException("deadline", "TimeoutError"));
  await assert.rejects(awaited, { name:"TimeoutError" });
  assert.ok(videoWaitLimitMs(1) > 60_000 && videoWaitLimitMs(100) <= 720_000);
});
