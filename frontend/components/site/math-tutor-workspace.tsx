"use client";

import { useEffect, useRef, useState, type FormEvent } from "react";
import katex from "katex";
import "katex/dist/katex.min.css";
import { createWhiteboardVideo, type WhiteboardStep } from "@/lib/math-whiteboard";

type Step = WhiteboardStep & { latex: string };
type Answer = {
  status: "solved" | "clarify";
  question?: string;
  clarification?: string;
  steps?: Step[];
  answer?: string;
  answer_latex?: string;
  check?: string;
  solution_token?: string;
  pages?: [number, number, number];
};

const input = "mt-1 w-full min-w-0 rounded-lg border border-[#aebed4] bg-white p-3 text-[#0b2347]";
const button = "inline-flex min-h-11 items-center justify-center rounded-xl bg-[#0b2a5b] px-4 py-3 text-sm font-bold text-white hover:bg-[#1a457e] focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[#0b2a5b] disabled:opacity-60";

function Formula({ latex }: { latex?: string }) {
  if (!latex) return null;
  const html = katex.renderToString(latex, { displayMode: true, throwOnError: false, trust: false, maxExpand: 200, maxSize: 12 });
  return <div className="overflow-x-auto rounded-lg bg-[#edf4ff] px-3 text-[#0b2347]" dangerouslySetInnerHTML={{ __html: html }} />;
}

function problemError(status: number, payload: Record<string, unknown>) {
  if (status === 429) return "The hourly tutor limit has been reached. Please try again later.";
  if (typeof payload.detail === "string") return payload.detail;
  if (status === 400 || status === 413) return "Check the file type, file size and chosen PDF pages, then try again.";
  return "The tutor couldn’t solve this question right now. Please try again.";
}

export function MathTutorWorkspace({ canNarrate }: { canNarrate: boolean }) {
  const [file, setFile] = useState<File | null>(null);
  const [answer, setAnswer] = useState<Answer | null>(null);
  const [notice, setNotice] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState<"solve" | "video" | null>(null);
  const [video, setVideo] = useState<{ url: string; captions: string; extension: string } | null>(null);
  const action = useRef<AbortController | null>(null);
  const workspace = useRef<HTMLDivElement>(null);
  useEffect(() => { workspace.current?.setAttribute("data-ready", "true"); }, []);
  useEffect(() => () => action.current?.abort(), []);
  useEffect(() => () => { if (video) { URL.revokeObjectURL(video.url); URL.revokeObjectURL(video.captions); } }, [video]);

  async function solve(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (action.current) return;
    const body = new FormData(event.currentTarget);
    const chosen = body.get("file");
    const submittedFile = chosen instanceof File && chosen.size > 0 ? chosen : null;
    if (!submittedFile) body.delete("file");
    if (!body.get("page_from")) body.delete("page_from");
    if (!body.get("page_to")) body.delete("page_to");
    if (!submittedFile && !String(body.get("question") || "").trim()) {
      setError("Type a question or choose a file first.");
      return;
    }
    const isPdf = submittedFile?.name.toLowerCase().endsWith(".pdf");
    const maximum = (isPdf ? 60 : 8) * 1024 * 1024;
    if (submittedFile && submittedFile.size > maximum) {
      setError("Choose a PDF up to 60 MB or an image up to 8 MB.");
      return;
    }
    const controller = new AbortController();
    action.current = controller;
    setBusy("solve"); setAnswer(null); setVideo(null); setError(""); setNotice("Reading your question and checking the solution…");
    try {
      let localPages: [number, number, number] | undefined;
      if (submittedFile && isPdf && submittedFile.size > 12 * 1024 * 1024) {
        const { PDFDocument } = await import("pdf-lib");
        setNotice("Preparing the selected pages on your device…");
        let original;
        try {
          original = await PDFDocument.load(await submittedFile.arrayBuffer(), { updateMetadata: false, throwOnInvalidObject: true });
        } catch {
          throw new Error("This PDF could not be opened. Unlock it or upload a smaller exported copy.");
        }
        const total = original.getPageCount();
        const first = Number(body.get("page_from") || 1);
        const last = Number(body.get("page_to") || Math.min(first + 5, total));
        if (!(first >= 1 && last <= total && last >= first && last - first < 6)) throw new Error("Choose up to six pages within your PDF.");
        const extract = await PDFDocument.create();
        const pages = await extract.copyPages(original, Array.from({ length: last - first + 1 }, (_, n) => first + n - 1));
        pages.forEach(page => extract.addPage(page));
        const bytes = await extract.save();
        if (bytes.byteLength > 12 * 1024 * 1024) throw new Error("These pages are too large to send. Choose fewer pages or compress the PDF.");
        body.set("file", new File([new Uint8Array(bytes)], "selected-pages.pdf", { type: "application/pdf" }));
        body.delete("page_from");
        body.delete("page_to");
        body.set("source_page_from", String(first));
        localPages = [first, last, total];
      }
      setNotice("Reading your question and checking the solution…");
      const response = await fetch("/dashboard/ai-math-tutor/solve", { method: "POST", body, signal: controller.signal, cache: "no-store" });
      const parsed = await response.json();
      if (!parsed || typeof parsed !== "object") throw new Error("The tutor returned an unreadable answer.");
      const payload = parsed as Record<string, unknown>;
      if (!response.ok) throw new Error(problemError(response.status, payload));
      if (payload.status !== "solved" && payload.status !== "clarify") throw new Error("The tutor returned an unreadable answer.");
      setAnswer({ ...(payload as Answer), ...(localPages ? { pages: localPages } : {}) });
    } catch (caught) {
      if (!controller.signal.aborted) setError(caught instanceof Error ? caught.message : "The tutor is unavailable.");
    } finally {
      action.current = null; setBusy(null); setNotice("");
    }
  }

  async function makeVideo() {
    if (action.current || !answer?.steps || !answer.solution_token) return;
    const controller = new AbortController();
    action.current = controller;
    setBusy("video"); setError(""); setVideo(null);
    try {
      const result = await createWhiteboardVideo(answer.steps, answer.solution_token, setNotice, controller.signal);
      if (!controller.signal.aborted) setVideo({ url: URL.createObjectURL(result.blob), captions: URL.createObjectURL(result.captions), extension: result.extension });
    } catch (caught) {
      if (!controller.signal.aborted) setError(caught instanceof Error ? caught.message : "The lesson video is unavailable.");
    } finally {
      action.current = null; setBusy(null); setNotice("");
    }
  }

  const pdf = file?.name.toLowerCase().endsWith(".pdf");
  return <div ref={workspace} className="space-y-5">
    <section className="rounded-2xl border border-[#dce4ef] bg-white p-4 sm:p-6" aria-labelledby="math-input">
      <p className="text-xs font-bold uppercase tracking-[.12em] text-[#245aab]">01 · Your question</p>
      <h2 id="math-input" className="mt-2 text-2xl font-bold text-[#0b2347]">What are you working on?</h2>
      <form onSubmit={solve} className="mt-4 space-y-4">
        <fieldset disabled={Boolean(busy)} className="space-y-4">
          <label className="block font-semibold">Question or instructions
            <textarea name="question" maxLength={1400} rows={4} className={input} placeholder="Example: On page 12, explain where I went wrong in question 4." />
          </label>
          <label className="block font-semibold">Upload handwritten work, a photo or a PDF
            <input name="file" type="file" accept=".jpg,.jpeg,.png,.webp,.pdf,application/pdf,image/jpeg,image/png,image/webp" onChange={event => setFile(event.target.files?.[0] ?? null)} className={input} aria-describedby="math-file-help" />
          </label>
          <p id="math-file-help" className="text-sm text-[#455775]">JPEG, PNG or WebP up to 8 MB; textbook, exam paper or worksheet PDF up to 60 MB. Choose up to six pages at a time. Larger PDFs are split on your device before upload.</p>
          {pdf && <div className="grid gap-3 sm:grid-cols-2">
            <label className="font-semibold">First page<input type="number" name="page_from" min={1} max={2000} placeholder="1" className={input} /></label>
            <label className="font-semibold">Last page<input type="number" name="page_to" min={1} max={2000} placeholder="Up to six pages" className={input} /></label>
          </div>}
          <p className="text-xs leading-5 text-[#455775]">Send only work you have permission to share. Cover names, learner numbers, and identifying details. Selected pages or the image are sent to an AI provider to answer the question.</p>
          <button className={button} type="submit">Solve step by step</button>
        </fieldset>
      </form>
    </section>
    {notice && <p role="status" className="rounded-xl bg-[#eaf3ff] p-4 text-[#0b2347]">{notice}</p>}
    {error && <p role="alert" className="rounded-xl bg-[#fff1ee] p-4 text-[#812416]">{error}</p>}
    {answer?.status === "clarify" && <p role="status" className="rounded-xl border border-[#ced9e8] bg-white p-4 text-[#0b2347]">{answer.clarification}</p>}
    {answer?.status === "solved" && <section className="rounded-2xl border border-[#dce4ef] bg-white p-4 sm:p-6" aria-labelledby="math-output">
      <p className="text-xs font-bold uppercase tracking-[.12em] text-[#245aab]">02 · Step-by-step solution</p>
      <h2 id="math-output" className="mt-2 text-2xl font-bold text-[#0b2347]">{answer.question}</h2>
      {answer.pages && <p className="mt-2 text-sm text-[#455775]">PDF pages {answer.pages[0]} to {answer.pages[1]} of {answer.pages[2]}.</p>}
      <ol className="mt-5 space-y-3">{answer.steps?.map((step, index) => <li key={index} className="space-y-2 rounded-xl border border-[#dbe4f2] p-4">
        <h3 className="font-bold text-[#0b2347]">{index + 1}. {step.title}</h3>
        <p className="leading-7 text-[#344764]">{step.explanation}</p>
        <Formula latex={step.latex} />
      </li>)}</ol>
      <div className="mt-4 space-y-2 rounded-xl bg-[#eaf6ee] p-4 text-[#173d2a]">
        <h3 className="font-bold">Final answer</h3><p>{answer.answer}</p><Formula latex={answer.answer_latex} />
        <p><strong>Check:</strong> {answer.check}</p>
      </div>
      <p className="mt-3 text-sm text-[#455775]">AI can misread handwriting or make mathematical mistakes. Compare the question and check each step.</p>
      {canNarrate && answer.solution_token && <section aria-labelledby="math-video-title" className="mt-6 border-t border-[#dce4ef] pt-5">
        <p className="text-xs font-bold uppercase tracking-[.12em] text-[#245aab]">03 · Whiteboard lesson</p>
        <h3 id="math-video-title" className="mt-2 text-xl font-bold">Watch these same steps explained</h3>
        <p className="my-3 text-sm text-[#455775]">The voice is AI-generated. Your written steps above are the lesson transcript. Save the video before closing this tab.</p>
        <button className={button} type="button" disabled={Boolean(busy)} onClick={makeVideo}>{video ? "Make the lesson again" : "Create narrated lesson video"}</button>
        {video && <div className="mt-4 space-y-3">
          <video controls playsInline aria-label="AI-narrated whiteboard lesson" src={video.url} className="w-full rounded-xl bg-[#0b2247]">
            <track kind="captions" src={video.captions} srcLang="en" label="English" />
          </video>
          <a href={video.url} download={`amaris-whiteboard-lesson.${video.extension}`} className={button}>Download lesson</a>
          <a href={video.captions} download="amaris-whiteboard-lesson.vtt" className="ml-3 underline">Download captions</a>
        </div>}
      </section>}
    </section>}
  </div>;
}
