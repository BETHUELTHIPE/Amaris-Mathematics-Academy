import { isVideoBusy, videoProgressCopy, type VideoProgressState } from "@/lib/math-video-progress";

export function MathVideoProgress({ value }: { value: VideoProgressState }) {
  const copy = videoProgressCopy(value);
  const busy = isVideoBusy(value);
  const upload = value.stage === "uploading" && value.total > 0 ? value : null;
  return (
    <div data-video-stage={value.stage}
      className="mt-4 space-y-2 rounded-xl border border-[#d5e3f5] bg-[#eef5ff] p-4 text-[#0b2347]">
      <p id="math-video-progress-status" role="status" aria-live="polite" aria-atomic="true"
        className="[overflow-wrap:anywhere] text-sm">
        <strong className="block font-bold">{copy.title}</strong>{copy.detail}
      </p>
      {busy && <progress aria-label={upload ? "Private video upload progress" : "Correction video in progress"}
        aria-describedby="math-video-progress-status"
        className="block h-2 w-full max-w-full rounded-full accent-[#245aab]"
        {...(upload ? { value: Math.min(upload.bytes, upload.total), max: upload.total } : {})} />}
    </div>
  );
}
