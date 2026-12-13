export type VideoStage = "requesting" | "narration" | "recording" | "uploading" | "finalizing" |
  "checking_status" | "queued" | "checking" | "rendering" | "verifying" | "saving" |
  "ready" | "failed" | "interrupted" | "tracking_paused";

export type VideoProgressState =
  | { stage: Exclude<VideoStage, "narration" | "recording" | "uploading"> }
  | { stage: "narration" | "recording"; step: number; total: number }
  | { stage: "uploading"; bytes: number; total: number };

export function videoProgressCopy(value: VideoProgressState) {
  switch (value.stage) {
    case "requesting": return { title: "Starting your lesson", detail: "Checking your lesson allowance. Please wait." };
    case "narration": return { title: "Preparing narration", detail: `Step ${value.step} of ${value.total}. Please keep this tab open.` };
    case "recording": return { title: "Recording your whiteboard", detail: `Step ${value.step} of ${value.total}. Please keep this tab open.` };
    case "uploading": return { title: "Saving your video privately", detail: "The upload bar shows the portions already accepted by private storage." };
    case "finalizing": return { title: "Waiting for the final checks", detail: "Please wait while the server confirms your video is ready." };
    case "checking_status": return { title: "Checking for your video", detail: "Please wait while the dashboard checks the latest server status." };
    case "queued": return { title: "Your correction video is queued", detail: "You can keep learning or return later. The server will keep working." };
    case "checking": return { title: "Checking your written corrections", detail: "The tutor is checking the lesson against your marked activity." };
    case "rendering": return { title: "Creating your correction video", detail: "Your private whiteboard lesson is being prepared. Please wait." };
    case "verifying": return { title: "Verifying your correction video", detail: "The server is checking the video before anyone is notified." };
    case "saving": return { title: "Saving your correction video", detail: "Please wait while the verified video is saved privately." };
    case "tracking_paused": return { title: "Live progress is paused", detail: "Your video may still be processing. Check the latest status before starting another lesson." };
    case "ready": return { title: "Your video is ready", detail: "You can watch it in My Maths Library." };
    case "failed": return { title: "Your video isn’t ready", detail: "Your written corrections are still here. You can try again if the lesson can be resumed." };
    case "interrupted": return { title: "No finished video confirmed", detail: "Recording stops if you close or reload the page. Check My Maths Library for any saved video before starting another lesson." };
  }
}

export function isVideoBusy(value: VideoProgressState) {
  return !["ready", "failed", "interrupted", "tracking_paused"].includes(value.stage);
}

export function videoWaitLimitMs(stepCount: number) {
  return Math.min(12 * 60_000, 90_000 + Math.max(1, stepCount) * 80_000);
}

export function waitWithAbort<T>(operation: Promise<T>, signal: AbortSignal): Promise<T> {
  return new Promise<T>((resolve, reject) => {
    const abort = () => reject(signal.reason);
    // Subscribe before reading the signal so no cancellation is lost. Attach
    // rejection handlers even when already aborted to avoid orphan rejections.
    signal.addEventListener("abort", abort, { once: true });
    if (signal.aborted) abort();
    void operation.then(resolve, reject).finally(() => signal.removeEventListener("abort", abort));
    if (signal.aborted) signal.removeEventListener("abort", abort);
  });
}

export type CorrectionWorkflowStatus =
  | "not_requested" | "reserved" | "upload_pending" | "expired" | "deleted"
  | "queued" | "checking" | "rendering" | "verifying" | "saving" | "ready" | "failed";

export const activityIdPattern = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
export const correctionActiveStages = new Set<CorrectionWorkflowStatus>(["queued", "checking", "rendering", "verifying", "saving"]);

type Workflow = { correction_video_status?: unknown; correction_video_asset_id?: unknown;
  correction_video_ready?: boolean; correction_video_requested?: boolean };

export function serverCorrectionProgress(workflow: Workflow | null | undefined) {
  const state = workflow?.correction_video_status ?? (workflow?.correction_video_ready === true ? "ready"
    : workflow?.correction_video_requested === true ? "reserved" : "not_requested");
  const asset = workflow?.correction_video_asset_id;
  if (state === "ready") return {
    stage: "ready" as const, assetId: typeof asset === "string" && activityIdPattern.test(asset) ? asset : null,
  };
  if (state === "failed") return { stage: "failed" as const, assetId: null };
  if (state === "expired" || state === "reserved" || state === "upload_pending") return { stage: "interrupted" as const, assetId: null };
  if (typeof state === "string" && correctionActiveStages.has(state as CorrectionWorkflowStatus)) {
    return { stage: state as "queued" | "checking" | "rendering" | "verifying" | "saving", assetId: null };
  }
  return null;
}

export function ownedActivityProgress(data: unknown, activityId: string) {
  if (!activityIdPattern.test(activityId) || !data || typeof data !== "object") return null;
  const history = (data as { history?: unknown }).history;
  if (!Array.isArray(history)) return null;
  const row = history.find(item => item && typeof item === "object" && item.id === activityId);
  // Review-pending/voided marks never advertise a correction lesson, even
  // if a render had already started before the review was requested.
  if (row?.review?.status === "pending" || row?.review?.status === "voided") return null;
  return row ? serverCorrectionProgress(row.workflow) : null;
}
