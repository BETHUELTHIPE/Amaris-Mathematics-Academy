"use client";

import { useState, type FormEvent } from "react";
import { attachUploads } from "@/lib/direct-upload";

export function HomeworkForm({ reference }: { reference: string }) {
  const action = `/api/homework/${encodeURIComponent(reference)}`;
  const [progress, setProgress] = useState("");
  const [error, setError] = useState("");

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (progress) return;
    const data = new FormData(event.currentTarget);
    setError("");
    setProgress("Uploading…");
    try {
      await attachUploads(data, ["file"], "homework", setProgress, 10 * 1024 * 1024);
      setProgress("Submitting your homework…");
      const response = await fetch(action, { method: "POST", body: data });
      if (response.redirected) { window.location.assign(response.url); return; }
      const body = await response.json().catch(() => ({})) as { detail?: string };
      throw new Error(body.detail || "Upload could not be confirmed. Refresh and check your submission before retrying.");
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Upload could not be confirmed. Please try again.");
      setProgress("");
    }
  }

  return <form method="post" encType="multipart/form-data" action={action} onSubmit={submit} className="mt-3 grid gap-3" aria-busy={Boolean(progress)}>
    <label className="grid gap-2 text-sm">Choose your completed work (PDF, DOCX, XLSX, PPTX or TXT, up to 1 GB)
      <input type="file" name="file" accept=".pdf,.docx,.xlsx,.pptx,.txt" required className="w-full min-w-0 rounded border p-2" />
    </label>
    {progress && <p role="status" className="text-sm">{progress} Keep this page open.</p>}
    {error && <p role="alert" className="text-sm text-[#9b2525]">{error}</p>}
    <button disabled={Boolean(progress)} className="min-h-11 rounded-full bg-[#0b2a5b] px-5 font-semibold text-white disabled:opacity-60" type="submit">Submit homework privately</button>
  </form>;
}
