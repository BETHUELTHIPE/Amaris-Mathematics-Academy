"use client";

import { useEffect, useRef, useState, type FormEvent } from "react";
import { CorrectionLessonPlayer } from "@/components/site/correction-lesson-player";
import { MathActivityPanel } from "@/components/site/math-activity-panel";
import katex from "katex";
import "katex/dist/katex.min.css";
import { createWhiteboardVideo, supportedWhiteboardFormat, type WhiteboardStep } from "@/lib/math-whiteboard";
import { MathVideoProgress } from "@/components/site/math-video-progress";
import { activityIdPattern, correctionActiveStages, ownedActivityProgress, serverCorrectionProgress,
  waitWithAbort, videoWaitLimitMs, type VideoProgressState } from "@/lib/math-video-progress";
import { grades, uploadVaultFile, vaultWatchUrl, type VaultItem } from "@/lib/math-tutor-vault";

type Reference = { edition: string; title: string; url: string; license_url: string; section: string };

function publisherSources(values: Reference[] | undefined) {
  if (!Array.isArray(values)) return [];
  const seen = new Set<string>();
  return values.slice(0, 3).filter(item => {
    if (!item || typeof item.title !== "string" || typeof item.url !== "string"
      || !/^https:\/\/www\.siyavula\.com\/downloads\/books\/[a-z-]+\/[A-Za-z0-9_-]+_CC-BY\.epub(?:\?download=1)?$/.test(item.url)
      || seen.has(item.url)) return false;
    seen.add(item.url);
    return true;
  });
}

type Step = WhiteboardStep & { latex: string };
type Answer = {
  status: "solved" | "clarify";
  corrections?: boolean;
  question?: string;
  clarification?: string;
  steps?: Step[];
  answer?: string;
  answer_latex?: string;
  check?: string;
  solution_token?: string;
  lessonContext?: { grade: string; topic: string };
  pages?: [number, number, number];
  related_references?: Reference[];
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

type Quota = { limit: number; remaining: number; resetAt: string | null };
type Attempt = { key: string; generationId?: string; recording?: { blob: Blob; extension: string } };
type CorrectionContext = { id: string; topic: string };

export function MathTutorWorkspace({ canPractise, canNarrate, initialQuota, saved, initialOffset, owner }: {
  canPractise?: boolean;
  canNarrate: boolean;
  initialQuota: Quota;
  saved: VaultItem[];
  initialOffset: number | null;
  owner: { name: string; email: string; mobile: string | null };
}) {
  const [file, setFile] = useState<File | null>(null);
  const [answer, setAnswer] = useState<Answer | null>(null);
  const [notice, setNotice] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState<"solve" | "video" | null>(null);
  const [archive, setArchive] = useState(saved);
  const [nextOffset, setNextOffset] = useState(initialOffset);
  const [loadingMore, setLoadingMore] = useState(false);
  const [source, setSource] = useState<VaultItem | null>(null);
  const [grade, setGrade] = useState("");
  const [topic, setTopic] = useState("");
  const [video, setVideo] = useState<Pick<VaultItem, "id" | "topic"> | null>(null);
  const [videoRevision, setVideoRevision] = useState(0);
  const [videoProgress, setVideoProgress] = useState<VideoProgressState | null>(null);
  const [correction, setCorrection] = useState<CorrectionContext | null>(null);
  const [verifiedCorrectionEnabled, setVerifiedCorrectionEnabled] = useState(false);
  const [correctionWatch, setCorrectionWatch] = useState<CorrectionContext | null>(null);
  const [correctionAssetId, setCorrectionAssetId] = useState<string | null>(null);
  const [quota, setQuota] = useState(initialQuota);
  const [canRetry, setCanRetry] = useState(false);
  const uploadInput = useRef<HTMLInputElement>(null);
  const attempt = useRef<Attempt | null>(null);
  const action = useRef<AbortController | null>(null);
  useEffect(() => {
    if (!quota.resetAt) return;
    const refresh = async () => {
      try {
        const response = await fetch("/dashboard/ai-math-tutor/generation", { cache: "no-store" });
        if (!response.ok) return;
        const data = await response.json() as { videos_limit: number; videos_remaining: number; videos_reset_at: string };
        if (!action.current) {
          attempt.current = null;
          setCanRetry(false);
        }
        setQuota({ limit: data.videos_limit, remaining: data.videos_remaining, resetAt: data.videos_reset_at });
      } catch { /* The server will still enforce the cap and a refresh can retry. */ }
    };
    const delay = new Date(quota.resetAt).getTime() - Date.now();
    const timer = window.setTimeout(() => void refresh(), Math.min(2_147_483_647, Math.max(250, delay + 500)));
    return () => window.clearTimeout(timer);
  }, [quota.resetAt]);
  const workspace = useRef<HTMLDivElement>(null);
  const output = useRef<HTMLElement>(null);
  useEffect(() => { if (answer?.corrections) output.current?.scrollIntoView({ block: "nearest" }); }, [answer]);
  const player = useRef<HTMLDivElement>(null);
  useEffect(() => { if (video) player.current?.scrollIntoView({ block: "nearest" }); }, [video]);
  useEffect(() => { workspace.current?.setAttribute("data-ready", "true"); }, []);
  useEffect(() => () => action.current?.abort(), []);

  useEffect(() => {
    if (!correctionWatch) return;
    const { id } = correctionWatch;
    const controller = new AbortController();
    let timer: number | undefined;
    let unreliable = 0;
    // Poll only while the owner is viewing this activity. Leaving the page
    // closes this watcher, not the separate server-side render.
    const deadline = Date.now() + 4 * 60_000;
    const pause = () => {
      if (controller.signal.aborted) return;
      setVideoProgress({ stage: "tracking_paused" });
      setCorrectionWatch(null);
    };
    const poll = async () => {
      if (controller.signal.aborted) return;
      if (Date.now() >= deadline) { pause(); return; }
      try {
        const signal = AbortSignal.any([controller.signal, AbortSignal.timeout(8_000)]);
        const response = await fetch("/dashboard/ai-math-tutor/activities", { cache: "no-store", signal });
        if ([401, 403, 404].includes(response.status)) { pause(); return; }
        if (!response.ok) throw new Error("Progress temporarily unavailable");
        const progress = ownedActivityProgress(await response.json(), id);
        if (controller.signal.aborted) return;
        if (!progress || (progress.stage === "ready" && !progress.assetId)) throw new Error("No confirmed video status");
        unreliable = 0;
        setVideoProgress({ stage: progress.stage });
        if (progress.stage === "ready") {
          setCorrectionAssetId(progress.assetId);
          // Keep previously paged files; only add the exact newly verified
          // asset if it is present on the first private vault page.
          try {
            const library = await fetch("/dashboard/ai-math-tutor/vault", { cache: "no-store",
              signal: AbortSignal.any([controller.signal, AbortSignal.timeout(5_000)]) });
            if (library.ok && !controller.signal.aborted) {
              const data = await library.json() as { items?: VaultItem[] };
              const item = Array.isArray(data.items) ? data.items.find(entry => entry.kind === "lesson" && entry.id === progress.assetId) : null;
              if (item && !controller.signal.aborted) setArchive(old => [item, ...old.filter(entry => entry.id !== item.id)]);
            }
          } catch { /* The authorized exact asset can still be watched. */ }
        }
        if (["ready", "failed", "interrupted"].includes(progress.stage)) {
          if (!controller.signal.aborted) {
            setVideoRevision(current => current + 1);
            setCorrectionWatch(null);
          }
          return;
        }
      } catch {
        if (controller.signal.aborted) return;
        unreliable++;
        if (unreliable >= 3) { pause(); return; }
      }
      timer = window.setTimeout(() => void poll(), 4_000);
    };
    void poll();
    return () => {
      controller.abort();
      if (timer !== undefined) window.clearTimeout(timer);
    };
  }, [correctionWatch]);

  async function solve(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (action.current) return;
    const form = new FormData(event.currentTarget);
    const selected = form.get("file");
    const selectedFile = selected instanceof File && selected.size > 0 ? selected : null;
    const question = String(form.get("question") || "").trim();
    const referenceSubject = String(form.get("reference_subject") || "");
    const activityTopic = source?.topic ?? topic.trim().replace(/\s+/g, " ");
    if (!grade || !activityTopic) { setError("Choose the grade and enter the topic for this work."); return; }
    if (!selectedFile && !source && !question) { setError("Type a question or choose your work first."); return; }
    const controller = new AbortController();
    action.current = controller;
    attempt.current = null; setCanRetry(false);
    setBusy("solve"); setAnswer(null); setVideo(null); setVideoProgress(null); setError("");
    setCorrection(null); setCorrectionWatch(null); setCorrectionAssetId(null);
    try {
      let asset = source;
      if (selectedFile && !asset) {
        const mime = selectedFile.type || (/\.pdf$/i.test(selectedFile.name) ? "application/pdf"
          : /\.jpe?g$/i.test(selectedFile.name) ? "image/jpeg"
          : /\.png$/i.test(selectedFile.name) ? "image/png" : "image/webp");
        const limit = mime === "application/pdf" ? 60 : 8;
        if (selectedFile.size > limit * 1024 * 1024) throw new Error(`This file exceeds ${limit} MB.`);
        asset = await uploadVaultFile(selectedFile, { kind: "source", grade, topic: activityTopic, mime }, controller.signal, setNotice);
        if (uploadInput.current) uploadInput.current.value = "";
        setFile(null);
        setTopic(asset.topic);
        setSource(asset);
        setArchive(old => [asset!, ...old.filter(item => item.id !== asset!.id)]);
      }
      setNotice("Reading your question and checking the solution…");
      const response = await fetch("/dashboard/ai-math-tutor/solve", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ question, grade, topic: activityTopic, ...(asset ? { asset: asset.id } : {}),
          ...(referenceSubject ? { reference_subject: referenceSubject, reference_language: String(form.get("reference_language") || "en") } : {}),
          ...(form.get("page_from") ? { page_from: Number(form.get("page_from")) } : {}),
          ...(form.get("page_to") ? { page_to: Number(form.get("page_to")) } : {}),
        }), signal: controller.signal, cache: "no-store",
      });
      const parsed = await response.json();
      if (!parsed || typeof parsed !== "object") throw new Error("The tutor returned an unreadable answer.");
      const payload = parsed as Record<string, unknown>;
      if (!response.ok) throw new Error(problemError(response.status, payload));
      if (payload.status !== "solved" && payload.status !== "clarify") throw new Error("The tutor returned an unreadable answer.");
      setAnswer({ ...(payload as Answer), lessonContext: { grade: asset?.grade ?? grade, topic: asset?.topic ?? activityTopic } });
    } catch (caught) {
      if (!controller.signal.aborted) setError(caught instanceof Error ? caught.message : "The tutor is unavailable.");
    } finally {
      action.current = null; setBusy(null); setNotice("");
    }
  }

  async function makeVideo() {
    if (action.current || correctionWatch || !answer?.steps?.length || !answer.solution_token || videoProgress?.stage === "ready") return;
    if (answer.corrections && (!verifiedCorrectionEnabled || !correction || !activityIdPattern.test(correction.id))) return;
    const controller = new AbortController();
    action.current = controller;
    setBusy("video"); setError(""); setVideo(null); setVideoProgress({ stage: "requesting" });
    const limit = window.setTimeout(() => controller.abort(new DOMException("Video deadline exceeded", "TimeoutError")),
      answer.corrections ? 25_000 : videoWaitLimitMs(answer.steps.length));
    let audio: AudioContext | undefined;
    try {
      let current = attempt.current ?? { key: crypto.randomUUID() };
      if (!answer.corrections && !current.recording) {
        if (!supportedWhiteboardFormat()) throw new Error("This browser can’t make a lesson video. Try a current Chrome or Edge browser.");
        // Start audio while the browser still recognizes the user's click.
        audio = new AudioContext();
        await waitWithAbort(audio.resume(), controller.signal);
      }
      attempt.current = current;
      setCanRetry(true);
      if (!current.generationId) {
        setVideoProgress({ stage: "requesting" });
        const response = await fetch("/dashboard/ai-math-tutor/generation", { method: "POST", cache: "no-store", signal: controller.signal,
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ attempt: current.key, solution_token: answer.solution_token,
            ...(answer.corrections ? { require_verified_correction: true } : {}) }),
        });
        const payload = await response.json() as {
          detail?: string; generation_id?: string; mode?: string; videos_limit?: number; videos_remaining?: number; videos_reset_at?: string;
        };
        if (!response.ok || !payload.generation_id) {
          if (response.status === 429 || response.status === 403) {
            attempt.current = null;
            setCanRetry(false);
          }
          if (response.status === 429) setQuota(old => ({ ...old, remaining: 0 }));
          throw new Error(payload.detail || "Could not start this lesson. Try again.");
        }
        setQuota({ limit: payload.videos_limit ?? quota.limit,
          remaining: payload.videos_remaining ?? quota.remaining, resetAt: payload.videos_reset_at ?? quota.resetAt });
        if (answer.corrections) {
          if (payload.mode !== "verified_correction" || !activityIdPattern.test(payload.generation_id) || !correction) {
            // Do not fall back to client-generated videos for assessed work.
            attempt.current = null;
            setCanRetry(false);
            throw new Error("Verified correction videos are not available right now. Your written corrections are still available.");
          }
          attempt.current = null;
          setCanRetry(false);
          setCorrectionAssetId(null);
          setVideoProgress({ stage: "checking_status" });
          setCorrectionWatch({ ...correction });
          setVideoRevision(value => value + 1);
          return;
        }
        current = { ...current, generationId: payload.generation_id };
        attempt.current = current;
      }
      if (answer.corrections) throw new Error("Reopen the written corrections before checking this video.");
      const lessonContext = answer.lessonContext;
      if (!lessonContext) throw new Error("Open the original solution before creating this video.");
      const generationId = current.generationId;
      if (!generationId) throw new Error("Missing lesson attempt. Please try again.");
      const result = current.recording ?? await createWhiteboardVideo(
        answer.steps, answer.solution_token, generationId, () => undefined, controller.signal, audio, setVideoProgress,
      );
      attempt.current = { ...current, recording: result };
      setVideoProgress({ stage: "uploading", bytes: 0, total: result.blob.size });
      const item = await uploadVaultFile(result.blob, { kind: "lesson", ...lessonContext,
        mime: result.extension === "mp4" ? "video/mp4" : "video/webm", solution_token: answer.solution_token,
        generation_id: generationId },
        controller.signal, () => undefined,
        (phase, bytes, total) => setVideoProgress(phase === "publishing" ? { stage: "finalizing" } : { stage: "uploading", bytes, total }));
      setVideoProgress({ stage: "ready" });
      attempt.current = null;
      setCanRetry(false);
      setArchive(old => [item, ...old.filter(entry => entry.id !== item.id)]);
      setVideo(item);
      // Class correction assets are opened only from authenticated server status.
    } catch (caught) {
      const timedOut = controller.signal.aborted && controller.signal.reason?.name === "TimeoutError";
      if (!controller.signal.aborted || timedOut) {
        setVideoProgress({ stage: "failed" });
        setError(timedOut
          ? "This lesson took too long to finish. Try again or check My Maths Library first."
          : caught instanceof Error ? caught.message : "The lesson video is unavailable.");
      }
    } finally {
      window.clearTimeout(limit);
      if (audio && audio.state !== "closed") void audio.close().catch(() => undefined);
      action.current = null; setBusy(null); setNotice("");
    }
  }

  async function loadOlderFiles() {
    if (loadingMore || nextOffset === null) return;
    setLoadingMore(true);
    try {
      const response = await fetch(`/dashboard/ai-math-tutor/vault?offset=${nextOffset}`, { cache: "no-store" });
      if (!response.ok) throw new Error("Could not load older files.");
      const payload = await response.json() as { items: VaultItem[]; next_offset: number | null };
      setArchive(old => [...old, ...payload.items.filter(item => !old.some(entry => entry.id === item.id))]);
      setNextOffset(payload.next_offset);
    } catch {
      setError("Could not load older files. Please try again.");
    } finally {
      setLoadingMore(false);
    }
  }

  const references = publisherSources(answer?.related_references);
  const pdf = source ? source.mime === "application/pdf" : file?.name.toLowerCase().endsWith(".pdf");
  return <div ref={workspace} className="space-y-5">
    <section className="rounded-2xl border border-[#dce4ef] bg-white p-4 sm:p-6" aria-labelledby="math-input">
      <p className="text-xs font-bold uppercase tracking-[.12em] text-[#245aab]">01 · Your question</p>
      <h2 id="math-input" className="mt-2 text-2xl font-bold text-[#0b2347]">What are you working on?</h2>
      <form onSubmit={solve} className="mt-4 space-y-4">
        <fieldset disabled={Boolean(busy)} className="space-y-4">
          <div className="grid gap-3 sm:grid-cols-2">
            <label className="font-semibold">Grade or level
              <select required value={grade} disabled={Boolean(source)} onChange={event => setGrade(event.target.value)} className={input}>
                <option value="">Choose a grade or level</option>
                {grades.map(([value, label]) => <option key={value} value={value}>{label}</option>)}
              </select>
            </label>
          </div>
          {["grade-10", "grade-11", "grade-12"].includes(grade) && <div className="grid gap-3 sm:grid-cols-2">
            <label className="font-semibold">CAPS textbook references <span className="font-normal">(optional)</span>
              <select name="reference_subject" className={input}>
                <option value="">No textbook references</option>
                <option value="mathematics">Mathematics</option>
                {grade === "grade-10" && <option value="mathematical-literacy">Mathematical Literacy</option>}
              </select>
            </label>
            <label className="font-semibold">Reference language
              <select name="reference_language" className={input}>
                <option value="en">English</option>
                <option value="af">Afrikaans</option>
              </select>
            </label>
            <p className="text-sm text-[#455775] sm:col-span-2">The tutor looks for related topics in verified books when available.</p>
          </div>}
          {archive.some(item => item.kind === "source") && <label className="block font-semibold">Use work from my private library
            <select value={source?.id ?? ""} className={input} onChange={event => {
              const item = archive.find(entry => entry.id === event.target.value && entry.kind === "source");
              if (uploadInput.current) uploadInput.current.value = "";
              setFile(null);
              setSource(item ?? null);
              if (item) { setGrade(item.grade); setTopic(item.topic); }
              else setTopic("");
            }}>
              <option value="">Choose saved work or upload below</option>
              {archive.filter(item => item.kind === "source").map(item =>
                <option value={item.id} key={item.id}>{item.topic} · {new Date(item.created_at).toLocaleDateString("en-ZA")}</option>)}
            </select>
          </label>}
          <label className="block font-semibold">Question or instructions
            <textarea name="question" maxLength={1400} rows={4} className={input} placeholder="Example: On page 12, explain where I went wrong in question 4." />
          </label>
          <label className="block font-semibold">Upload handwritten work, a photo or a PDF
            <input ref={uploadInput} name="file" type="file" accept=".jpg,.jpeg,.png,.webp,.pdf,application/pdf,image/jpeg,image/png,image/webp" onChange={event => {
              const next = event.target.files?.[0] ?? null;
              if (!next) { setFile(null); return; }
              setFile(next);
              setSource(null);
              if (source || file) setTopic("");
            }} className={input} aria-describedby="math-file-help" />
          </label>
          <p id="math-file-help" className="text-sm text-[#455775]">JPEG, PNG or WebP up to 8 MB; textbook, exam paper or worksheet PDF up to 60 MB. Choose up to six pages at a time. Your original is stored privately in S3; only the selected pages go to the AI.</p>
          <div>
            <label className="block font-semibold" htmlFor="math-upload-topic">Topic</label>
            <input id="math-upload-topic" required readOnly={Boolean(source)} maxLength={100} value={source?.topic ?? topic}
              onChange={event => setTopic(event.target.value)} placeholder="e.g. Number patterns" className={input} aria-describedby="math-upload-topic-help" />
            <p id="math-upload-topic-help" className="mt-1 text-sm text-[#455775]">{source
              ? "This is the topic saved with the selected work. Choose a new file to enter a different topic."
              : file ? "Enter the maths topic covered in this file." : "Enter the maths topic in the work you’re about to upload, or in your typed question."}</p>
          </div>
          {pdf && <div className="grid gap-3 sm:grid-cols-2">
            <label className="font-semibold">First page<input type="number" name="page_from" min={1} max={2000} placeholder="1" className={input} /></label>
            <label className="font-semibold">Last page<input type="number" name="page_to" min={1} max={2000} placeholder="Up to six pages" className={input} /></label>
          </div>}
          <p className="text-xs leading-5 text-[#455775]">Send only work you have permission to share. Cover names, learner numbers, and identifying details. Selected pages or the image are sent to an AI provider to answer the question.</p>
          <button className={button} type="submit">Solve step by step</button>
        </fieldset>
      </form>
    </section>
    {canPractise && <MathActivityPanel videoRevision={videoRevision} onExplain={canNarrate ? (item, result, verifiedEnabled) => {
      if (action.current) return;
      attempt.current = null; setCanRetry(false); setError(""); setVideo(null);
      const target = { id: item.id, topic: item.topic };
      const previous = serverCorrectionProgress(result.activity?.workflow ?? item.workflow);
      setCorrection(target);
      setVerifiedCorrectionEnabled(verifiedEnabled);
      setCorrectionAssetId(previous?.assetId ?? null);
      setVideoProgress(previous ? { stage: previous.stage } : null);
      setCorrectionWatch(previous && correctionActiveStages.has(previous.stage === "interrupted" ? "expired" : previous.stage) ? target : null);
      setAnswer({ status: "solved", corrections: true, question: "Let’s clear up these mistakes",
        answer: "Try a new question on the same topic when you’re ready.", check: "Review the method before starting your next activity.",
        steps: result.mistakes.map(mistake => ({
          title: "Question " + mistake.number, explanation: mistake.steps.join(" "), board: "Correct answer: " + mistake.answer,
          narration: "", latex: "",
        })), solution_token: result.solution_token ?? undefined });
    } : undefined} />}
    {notice && <p role="status" className="rounded-xl bg-[#eaf3ff] p-4 text-[#0b2347]">{notice}</p>}
    {error && <p role="alert" className="rounded-xl bg-[#fff1ee] p-4 text-[#812416]">{error}</p>}
    {answer?.status === "clarify" && <p role="status" className="rounded-xl border border-[#ced9e8] bg-white p-4 text-[#0b2347]">{answer.clarification}</p>}
    {answer?.status === "solved" && <section ref={output} className="rounded-2xl border border-[#dce4ef] bg-white p-4 sm:p-6" aria-labelledby="math-output">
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
      {references.length > 0 && <aside className="mt-4 rounded-xl border border-[#dbe4f2] p-4 text-sm" aria-label="Related textbook references">
        <p className="font-bold">Related textbook references</p>
        <ul className="mt-2 space-y-1">{references.map(source => <li key={source.url}>
          <a className="text-[#245aab] underline" href={source.url} target="_blank" rel="noreferrer">{source.title}</a>
        </li>)}</ul>
        <p className="mt-2 text-[#455775]">Source editions by Siyavula, <a className="underline" href="https://creativecommons.org/licenses/by/3.0/" target="_blank" rel="noreferrer">CC BY 3.0</a>.</p>
      </aside>}
      <p className="mt-3 text-sm text-[#455775]">AI can misread handwriting or make mathematical mistakes. Compare the question and check each step.</p>
      {canNarrate && answer.solution_token && <section aria-labelledby="math-video-title" className="mt-6 border-t border-[#dce4ef] pt-5">
        <p className="text-xs font-bold uppercase tracking-[.12em] text-[#245aab]">03 · Whiteboard lesson</p>
        <h3 id="math-video-title" className="mt-2 text-xl font-bold">Watch these same steps explained</h3>
        <p className="my-3 text-sm text-[#455775]">{answer.corrections
          ? "This lesson is based on your marked class activity. You can leave this page while it is prepared. Only you can watch it from your signed-in account."
          : "The voice is AI-generated. Your written steps above are the lesson transcript. Keep this tab open while the video is recorded and saved to your private library."}</p>
        <p className="mb-3 text-sm font-semibold text-[#0b2347]" aria-live="polite">
          {quota.remaining} of {quota.limit} new video lessons left today. Resets at midnight South African time.
        </p>
        {videoProgress?.stage === "ready" && correction && correctionAssetId && <button className={button} type="button"
          onClick={() => setVideo({ id: correctionAssetId, topic: correction.topic })}>Watch this correction video privately</button>}
        {videoProgress?.stage === "tracking_paused" && correction && <button className={button} type="button" onClick={() => {
          setVideoProgress({ stage: "checking_status" });
          setCorrectionWatch({ ...correction });
        }}>Check video progress</button>}
        {answer.corrections && !verifiedCorrectionEnabled && videoProgress?.stage !== "ready" &&
          <p className="text-sm font-semibold text-[#455775]">New verified correction videos are unavailable right now. Your written corrections are still here.</p>}
        {(!answer.corrections || verifiedCorrectionEnabled) && !["ready", "tracking_paused"].includes(videoProgress?.stage ?? "") && <button className={button} type="button"
          disabled={Boolean(busy || correctionWatch) || (quota.remaining === 0 && !canRetry)} onClick={makeVideo}>
          {busy === "video" || correctionWatch ? "Creating your video…" : canRetry ? "Retry this lesson"
            : quota.remaining === 0 ? "Daily video limit reached"
            : videoProgress?.stage === "interrupted" || (answer.corrections && videoProgress?.stage === "failed")
              ? "Start another video (uses a lesson)" : "Create and save narrated lesson"}
        </button>}
        {videoProgress && <MathVideoProgress value={videoProgress} />}
      </section>}
    </section>}
    <section aria-labelledby="private-math-library" className="space-y-4 rounded-2xl border border-[#dce4ef] bg-white p-4 sm:p-6">
      <div>
        <p className="text-xs font-bold uppercase tracking-[.12em] text-[#245aab]">My private files and lessons</p>
        <h2 id="private-math-library" className="mt-2 text-2xl font-bold text-[#0b2347]">My Maths Library</h2>
        <dl className="mt-3 grid gap-2 break-words text-sm sm:grid-cols-3">
          <div><dt className="font-bold">Full name</dt><dd>{owner.name}</dd></div>
          <div><dt className="font-bold">Email</dt><dd className="[overflow-wrap:anywhere]">{owner.email}</dd></div>
          <div><dt className="font-bold">Cell number</dt><dd>{owner.mobile || "Not on file"}</dd></div>
        </dl>
      </div>
      {video && <div ref={player} className="space-y-2">
        <h3 className="font-bold">{video.topic} · Private lesson</h3>
        <div className="relative">
          <CorrectionLessonPlayer key={video.id} asset={video.id} onStage={() => setVideoRevision(current => current + 1)} />
          <span aria-hidden="true" className="pointer-events-none absolute right-2 top-2 max-w-[80%] break-words rounded bg-[#0b2247] px-2 py-1 text-xs text-white">Private · {owner.name}</span>
        </div>
      </div>}
      {archive.length === 0 && <p className="text-sm text-[#455775]">Your uploaded work and completed videos will appear here.</p>}
      {grades.map(([code, label]) => {
        const items = archive.filter(item => item.grade === code);
        const topics = [...new Set(items.map(item => item.topic))].sort((a, b) => a.localeCompare(b));
        return topics.length > 0 && <section key={code} className="rounded-xl border border-[#dce4ef] p-3">
          <h3 className="font-bold text-[#0b2347]">{label}</h3>
          {topics.map(text => <div key={text} className="mt-3 rounded-lg bg-[#f2f6fb] p-3">
            <h4 className="font-semibold [overflow-wrap:anywhere]">{text}</h4>
            <ul className="mt-2 space-y-2">{items.filter(item => item.topic === text).map(item => <li key={item.id}
              className="flex flex-wrap items-center justify-between gap-2 text-sm">
              <span>{item.kind === "lesson" ? "Whiteboard lesson" : "Uploaded work"} · {new Date(item.created_at).toLocaleDateString("en-ZA")}</span>
              {item.kind === "lesson"
                ? <button type="button" className={button} onClick={() => setVideo(item)}>Watch privately</button>
                : <a className="font-semibold underline" href={vaultWatchUrl(item.id)}>Open my original</a>}
            </li>)}</ul>
          </div>)}
        </section>;
      })}
      {nextOffset !== null && <button className={button} type="button" onClick={loadOlderFiles} disabled={loadingMore}>{loadingMore ? "Loading…" : "Load older files"}</button>}
    </section>
  </div>;
}
