"use client";

import { useState, type ChangeEvent } from "react";
import { LoaderCircle, Upload, Video } from "lucide-react";
import { sendS3 } from "./video-upload-transport";

type Recording = { id: number; saved_at: string };
type Started = { id: number; url: string; headers: Record<string, string> };

async function call<T>(path: string, method: "POST" | "DELETE", body?: unknown): Promise<T> {
  const response = await fetch(path, {
    method, cache: "no-store", headers: { "Content-Type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  const data = (await response.json().catch(() => ({}))) as T & { detail?: unknown };
  if (!response.ok) throw new Error(typeof data.detail === "string" ? data.detail : "The recording could not be saved. Try again.");
  return data;
}

/** The videos of one class. A tutor adds what Zoom saved on their computer. */
export function ClassRecordings({ reference, initial, canUpload }: { reference: string; initial: Recording[]; canUpload: boolean }) {
  const [recordings, setRecordings] = useState(initial);
  const [progress, setProgress] = useState<number | null>(null);
  const [notice, setNotice] = useState("");
  const [error, setError] = useState("");
  const base = `/api/class-recordings/${encodeURIComponent(reference)}`;
  const busy = progress !== null;

  async function run(work: () => Promise<string>) {
    setError("");
    setNotice("");
    try {
      setNotice(await work());
    } catch (problem) {
      setError(problem instanceof Error ? problem.message : "The connection was interrupted. Try again.");
    } finally {
      setProgress(null);
    }
  }

  function upload(event: ChangeEvent<HTMLInputElement>) {
    const input = event.currentTarget;
    const file = input.files?.[0];
    if (!file) return;
    setProgress(0);
    void run(async () => {
      const started = await call<Started>(base, "POST", { filename: file.name, size: file.size });
      await sendS3(started.url, started.headers, file, (fraction) => setProgress(Math.round(fraction * 100)));
      const saved = await call<Recording>(`${base}/${started.id}`, "POST");
      setRecordings((current) => [...current, saved]);
      return "Recording saved. Your student can watch it now. Please delete the copy on your computer.";
    }).finally(() => { input.value = ""; });
  }

  function remove(id: number) {
    void run(async () => {
      await call(`${base}/${id}`, "DELETE");
      setRecordings((current) => current.filter((item) => item.id !== id));
      return "Removed. Your student can no longer watch that video.";
    });
  }

  return (
    <section className="mt-4 rounded-xl border border-[#dce4ef] p-4 text-sm" aria-label="Class recording">
      <h4 className="font-semibold">Class recording</h4>
      {recordings.map((item, index) => (
        <p key={item.id} className="mt-2 flex flex-wrap items-center gap-x-4 gap-y-1">
          <a href={`${base}/${item.id}?role=tutor`} target="_blank" rel="noreferrer" className="inline-flex min-h-11 items-center gap-2 font-semibold text-[#1f5bbd] underline">
            <Video aria-hidden="true" className="size-4" /> Watch {recordings.length === 1 ? "the class" : `part ${index + 1}`}
          </a>
          {canUpload && <button type="button" disabled={busy} onClick={() => remove(item.id)} className="min-h-11 text-[#ae3232] underline disabled:opacity-60">Wrong video? Remove</button>}
        </p>
      ))}
      {canUpload && (
        <>
          <p className="mt-2 leading-6 text-[#60708a]">{recordings.length ? "Did the recording stop and start again? Add the other part." : "Upload the MP4 video that Zoom saved on your computer, up to 4 GB."}</p>
          <label className={`mt-3 inline-flex min-h-11 items-center gap-2 rounded-full border border-[#0b2a5b] px-5 font-bold text-[#0b2a5b] focus-within:outline-2 focus-within:outline-offset-2 ${busy ? "opacity-60" : "cursor-pointer"}`}>
            {busy ? <LoaderCircle aria-hidden="true" className="size-4 animate-spin" /> : <Upload aria-hidden="true" className="size-4" />}
            {busy ? `Uploading ${progress}%` : recordings.length ? "Upload another part" : "Upload recording"}
            <input type="file" accept=".mp4,.m4v,.webm" disabled={busy} onChange={upload} className="sr-only" />
          </label>
          {busy && <p className="mt-2 text-[#60708a]">Keep this page open until the upload is done.</p>}
        </>
      )}
      {notice && <p role="status" className="mt-3 text-[#13715f]">{notice}</p>}
      {error && <p role="alert" className="mt-3 text-[#9b2525]">{error}</p>}
    </section>
  );
}
