import { waitWithAbort, type VideoProgressState } from "@/lib/math-video-progress";
import { isMathNarrationMime } from "@/lib/math-narration-content";

export type WhiteboardStep = { title: string; explanation: string; board: string; narration: string };
type Progress = (note: string) => void;

function lines(context: CanvasRenderingContext2D, text: string, max: number) {
  const result: string[] = [];
  let current = "";
  for (const word of text.split(/\s+/)) {
    const next = current ? `${current} ${word}` : word;
    if (current && context.measureText(next).width > max) {
      result.push(current);
      current = word;
    } else current = next;
  }
  if (current) result.push(current);
  return result;
}

function draw(canvas: HTMLCanvasElement, step: WhiteboardStep, index: number, total: number) {
  const ctx = canvas.getContext("2d");
  if (!ctx) throw new Error("This browser cannot draw the whiteboard.");
  ctx.fillStyle = "#f5f8fc";
  ctx.fillRect(0, 0, canvas.width, canvas.height);
  ctx.fillStyle = "#0b2247";
  ctx.fillRect(0, 0, canvas.width, 102);
  ctx.fillStyle = "#ffffff";
  ctx.font = "bold 30px system-ui";
  ctx.fillText("AMARIS  /  MATHEMATICS TUTOR", 62, 64);
  ctx.fillStyle = "#ffffff";
  ctx.fillRect(54, 140, 1172, 522);
  ctx.fillStyle = "#265db0";
  ctx.font = "bold 24px system-ui";
  ctx.fillText(`STEP ${index + 1} OF ${total}   ·   AI NARRATION`, 100, 197);
  ctx.fillStyle = "#0b2247";
  ctx.font = "bold 39px system-ui";
  ctx.fillText(step.title, 100, 256, 1070);
  ctx.font = "44px serif";
  const equation = lines(ctx, step.board, 1050);
  equation.forEach((part, i) => ctx.fillText(part, 100, 333 + i * 51, 1050));
  ctx.font = "28px system-ui";
  const copy = lines(ctx, step.explanation, 1050);
  const start = 353 + equation.length * 51;
  const spacing = Math.min(30, (539 - start) / Math.max(1, copy.length - 1));
  copy.forEach((part, i) => ctx.fillText(part, 100, start + i * spacing, 1050));
  ctx.fillStyle = "#0b2247";
  ctx.fillRect(54, 563, 1172, 99);
  ctx.fillStyle = "#fff";
  ctx.font = "22px system-ui";
  lines(ctx, step.narration, 1050).slice(0, 3).forEach((part, i) => ctx.fillText(part, 100, 591 + i * 25, 1050));
}

export function supportedWhiteboardFormat() {
  if (typeof MediaRecorder === "undefined" || typeof AudioContext === "undefined" ||
    typeof HTMLCanvasElement === "undefined" || !HTMLCanvasElement.prototype.captureStream) return undefined;
  return ["video/webm;codecs=vp9,opus", "video/webm;codecs=vp8,opus", "video/mp4"].find(type => MediaRecorder.isTypeSupported(type));
}

export async function createWhiteboardVideo(
  steps: WhiteboardStep[], token: string, generationId: string, onProgress: Progress, signal: AbortSignal, preparedAudio?: AudioContext,
  onPhase?: (state: VideoProgressState) => void,
): Promise<{ blob: Blob; extension: string }> {
  const canvas = document.createElement("canvas");
  canvas.width = 1280;
  canvas.height = 720;
  const mime = supportedWhiteboardFormat();
  if (!mime) throw new Error("No supported video recording format was found in this browser.");
  const audio = preparedAudio ?? new AudioContext();
  const buffers: AudioBuffer[] = [];
  const playback = new AbortController();
  let video: MediaStream | undefined;
  let combined: MediaStream | undefined;
  let recorder: MediaRecorder | undefined;
  const cancel = () => playback.abort();
  signal.addEventListener("abort", cancel, { once: true });
  try {
    signal.throwIfAborted();
    await waitWithAbort(audio.resume(), signal);
    for (let index = 0; index < steps.length; index++) {
      onProgress(`Preparing narration for step ${index + 1} of ${steps.length}…`);
      onPhase?.({ stage: "narration", step: index + 1, total: steps.length });
      const response = await fetch("/dashboard/ai-math-tutor/narration", {
        method: "POST", cache: "no-store", signal,
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ solution_token: token, generation_id: generationId, step: index + 1 }),
      });
      if (!response.ok || !isMathNarrationMime(response.headers.get("content-type"))) {
        if (response.status === 429) throw new Error("The narration limit has been reached. Try again later.");
        throw new Error("Narration is unavailable for this lesson. Your written solution is still here.");
      }
      const buffer = await waitWithAbort(audio.decodeAudioData(await response.arrayBuffer()), signal);
      if (buffer.duration <= 0 || buffer.duration > 60) throw new Error("The narration was too long to record.");
      buffers.push(buffer);
    }
    const output = audio.createMediaStreamDestination();
    draw(canvas, steps[0], 0, steps.length);
    video = canvas.captureStream(15);
    combined = new MediaStream([...video.getVideoTracks(), ...output.stream.getAudioTracks()]);
    const capture = new MediaRecorder(combined, { mimeType: mime, videoBitsPerSecond: 2_500_000 });
    recorder = capture;
    const chunks: Blob[] = [];
    const finished = new Promise<Blob>((resolve, reject) => {
      capture.ondataavailable = event => { if (event.data.size) chunks.push(event.data); };
      capture.onstop = () => resolve(new Blob(chunks, { type: capture.mimeType }));
      capture.onerror = () => {
        playback.abort();
        reject(new Error("This browser couldn't record the lesson."));
      };
    });
    void finished.catch(() => undefined);
    if (buffers.reduce((sum, buffer) => sum + buffer.duration, 0) + steps.length > 895) throw new Error("This lesson would exceed 15 minutes.");
    const recordingStart = performance.now();
    capture.start(500);
    for (let index = 0; index < steps.length; index++) {
      playback.signal.throwIfAborted();
      if (performance.now() - recordingStart > 895000) throw new Error("This lesson would exceed 15 minutes.");
      onProgress(`Recording step ${index + 1} of ${steps.length}. Keep this tab open.`);
      onPhase?.({ stage: "recording", step: index + 1, total: steps.length });
      draw(canvas, steps[index], index, steps.length);
      // Redraw once per step and request a capture frame periodically so the
      // static whiteboard remains present throughout that step's narration.
      const refresh = window.setInterval(() => draw(canvas, steps[index], index, steps.length), 150);
      const source = audio.createBufferSource();
      source.buffer = buffers[index];
      source.connect(output);
      try {
        await new Promise<void>((resolve, reject) => {
          const abort = () => {
            source.stop();
            reject(playback.signal.reason);
          };
          playback.signal.addEventListener("abort", abort, { once: true });
          source.onended = () => {
            playback.signal.removeEventListener("abort", abort);
            resolve();
          };
          source.start();
        });
      } finally {
        clearInterval(refresh);
        source.disconnect();
      }
    }
    if (performance.now() - recordingStart > 900000) throw new Error("This lesson exceeds 15 minutes.");
    capture.stop();
    const blob = await waitWithAbort(finished, signal);
    if (!blob.size) throw new Error("No video was recorded. Please try again.");
    return { blob, extension: mime.startsWith("video/mp4") ? "mp4" : "webm" };
  } finally {
    signal.removeEventListener("abort", cancel);
    if (recorder && recorder.state !== "inactive") recorder.stop();
    combined?.getTracks().forEach(track => track.stop());
    video?.getTracks().forEach(track => track.stop());
    if (audio.state !== "closed") void audio.close().catch(() => undefined);
  }
}
