"use client";

import { useId, useState, type FormEvent } from "react";
import type { AssignedTutorVideo, AssignedTutorVideoLibrary } from "@/lib/tutor-api";
import { sendS3 } from "./video-upload-transport";

type Ticket = { ticket: string; url: string; headers: Record<string, string> };

async function requestUpload<T>(body: Record<string, unknown>): Promise<T> {
  const response = await fetch("/api/tutor-videos", {
    method: "POST",
    cache: "no-store",
    headers: { "Content-Type": "application/json", Accept: "application/json" },
    body: JSON.stringify(body),
  });
  const result = await response.json();
  if (!response.ok) {
    const detail = (result as { detail?: unknown } | null)?.detail;
    throw new Error(typeof detail === "string" ? detail : "The request video couldn't be submitted.");
  }
  return result as T;
}

function RequestUpload({ item, enabled }: { item: AssignedTutorVideo; enabled: boolean }) {
  const inputId = useId();
  const [entry, setEntry] = useState(item);
  const [file, setFile] = useState<File | null>(null);
  const [ticket, setTicket] = useState<Ticket | null>(null);
  const [uploaded, setUploaded] = useState(false);
  const [progress, setProgress] = useState<number | null>(null);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState("");
  const [error, setError] = useState("");

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!file || busy || !enabled || !entry.can_upload) return;
    const form = event.currentTarget;
    setBusy(true);
    setError("");
    setMessage("");
    try {
      const upload = ticket ?? await requestUpload<Ticket>({
        action: "request-start", request_id: item.id, filename: file.name, size: file.size,
      });
      setTicket(upload);
      if (!uploaded) {
        setProgress(0);
        try {
          await sendS3(upload.url, upload.headers, file, fraction => setProgress(Math.round(fraction * 100)));
        } catch (failure) {
          setTicket(null);
          throw failure;
        }
        setUploaded(true);
      }
      const result = await requestUpload<AssignedTutorVideo>({
        action: "request-finish", request_id: item.id, ticket: upload.ticket,
      });
      setEntry(result);
      setProgress(null);
      setTicket(null);
      setUploaded(false);
      setFile(null);
      form.reset();
      setMessage("Video sent to Amaris for review. The student cannot watch it until staff approve it.");
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : "The connection was interrupted. Try again.");
    } finally {
      setBusy(false);
    }
  }

  return <li className="min-w-0 rounded-2xl border border-[#dce4ef] p-4">
    <p className="break-words font-semibold [overflow-wrap:anywhere]">{entry.topic}</p>
    <p className="text-sm text-[#53647b]">{entry.programme} · {entry.subject} · {entry.level} · {entry.status_label}</p>
    {enabled && entry.can_upload && <form onSubmit={submit} className="mt-4 space-y-3">
      <label htmlFor={inputId} className="block text-sm font-semibold">Private MP4 for {entry.topic}</label>
      <input id={inputId} type="file" accept=".mp4,video/mp4" required disabled={busy}
        className="block w-full min-w-0 rounded-lg border border-[#b9c9df] p-2.5 text-sm"
        onChange={event => {
          setFile(event.target.files?.[0] ?? null);
          setTicket(null); setUploaded(false); setProgress(null); setError(""); setMessage("");
        }} />
      {progress !== null && <progress aria-label="Requested video upload progress" className="w-full" max={100} value={progress} />}
      <button type="submit" disabled={busy} className="min-h-12 rounded-full bg-[#0b2a5b] px-6 font-semibold text-white disabled:opacity-60">
        {busy ? "Submitting…" : uploaded ? "Retry review submission" : "Submit requested video for review"}
      </button>
    </form>}
    {message && <p role="status" className="mt-3 text-sm text-[#136950]">{message}</p>}
    {error && <p role="alert" className="mt-3 text-sm text-[#9b2525]">{error}</p>}
  </li>;
}

export function TutorRequestedVideos({ library }: { library: AssignedTutorVideoLibrary }) {
  return <section id="requested-student-videos" aria-labelledby="requested-student-videos-title"
    className="rounded-[2rem] border border-[#dce4ef] bg-white p-5 sm:p-9">
    <h2 id="requested-student-videos-title" className="text-2xl font-semibold">Requested student videos</h2>
    <p className="mt-2 text-sm text-[#53647b]">Upload a private MP4 for a paid request assigned to you. Amaris staff review it before the student can watch.</p>
    {!library.s3_enabled && <p role="status" className="mt-4 text-sm text-[#9b2525]">Private uploads are temporarily unavailable.</p>}
    {library.requests.length
      ? <ul className="mt-4 grid gap-3">{library.requests.map(item => <RequestUpload key={item.id} item={item} enabled={library.s3_enabled} />)}</ul>
      : <p className="mt-4 text-sm text-[#53647b]">There are no active paid video requests assigned to you.</p>}
  </section>;
}
