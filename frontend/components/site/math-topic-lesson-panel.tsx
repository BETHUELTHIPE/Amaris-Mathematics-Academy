"use client";

import { useCallback, useEffect, useRef, useState, type FormEvent } from "react";
import { vaultWatchUrl } from "@/lib/math-tutor-vault";

type Job = { generation_id: string; stage: string; topic: string; asset_id: string | null; duration_seconds: number;
  videos_remaining: number; videos_limit: number; videos_reset_at: string };
const endpoint = "/dashboard/ai-math-tutor/topics";
const labels: Record<string, string> = { queued: "Queued", checking: "Checking curriculum and past papers",
  rendering: "Creating the lesson", verifying: "Checking video quality", saving: "Saving privately",
  ready: "Ready to watch", failed: "Lesson unavailable" };

export function MathTopicLessonPanel() {
  const [jobs, setJobs] = useState<Job[]>([]);
  const [grade, setGrade] = useState("10");
  const [curriculum, setCurriculum] = useState("caps");
  const [subject, setSubject] = useState("mathematics");
  const [topic, setTopic] = useState("");
  const [language, setLanguage] = useState("en");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [loaded, setLoaded] = useState(false);
  const [playing, setPlaying] = useState<string | null>(null);
  const attempt = useRef<{ key: string; id: string } | null>(null);
  const active = jobs.some(job => job.stage !== "ready" && job.stage !== "failed");
  const refresh = useCallback(async (signal?: AbortSignal) => {
    const response = await fetch(endpoint, { cache: "no-store", signal });
    if (!response.ok) throw new Error("Could not load your topic lessons.");
    const data = await response.json() as { items: Job[] };
    if (!Array.isArray(data.items)) throw new Error("Could not load your topic lessons.");
    setJobs(data.items);
    setLoaded(true);
  }, []);
  useEffect(() => {
    const controller = new AbortController();
    let timer: ReturnType<typeof setTimeout>;
    async function poll() {
      try { await refresh(controller.signal); }
      catch { if (!controller.signal.aborted) setError("Could not refresh lesson status. Please try again."); }
      if (!controller.signal.aborted) timer = setTimeout(poll, active ? 5000 : 30000);
    }
    void poll();
    return () => { controller.abort(); clearTimeout(timer); };
  }, [refresh, active]);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy || active || !topic.trim()) return;
    setBusy(true); setError("");
    const fields = { curriculum, grade: Number(grade), subject, language, topic: topic.trim() };
    const key = JSON.stringify(fields);
    if (attempt.current?.key !== key) attempt.current = { key, id: crypto.randomUUID() };
    try {
      const response = await fetch(endpoint, { method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ ...fields, attempt: attempt.current.id }), cache: "no-store" });
      const data = await response.json() as Partial<Job> & { detail?: unknown };
      if (!response.ok) throw new Error(typeof data.detail === "string" ? data.detail : "Check your grade, subject and approved topic.");
      if (typeof data.generation_id !== "string" || typeof data.stage !== "string" || typeof data.topic !== "string") throw new Error("Invalid lesson response.");
      const job = data as Job;
      setJobs(previous => [job, ...previous.filter(item => item.generation_id !== job.generation_id)]);
      attempt.current = null;
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "Topic lesson could not be requested.");
    } finally { setBusy(false); }
  }

  const input = "w-full min-w-0 rounded-lg border border-[#c6d4e5] bg-white p-2 text-[#0b2347]";
  return <section aria-labelledby="topic-lesson-title" className="my-5 space-y-4 rounded-2xl border border-[#dce4ef] bg-white p-4 sm:p-6 text-[#0b2347]">
    <h2 id="topic-lesson-title" className="text-xl font-bold">Full-topic video lessons</h2>
    <p className="text-sm text-[#455775]">Learn a CAPS, IEB or NC(V) topic in up to 15 minutes, with clear step-by-step teaching and approved examination examples from 2015–2025. A complete approved archive is required. The narration is AI-generated.</p>
    <form onSubmit={submit} className="grid gap-3 sm:grid-cols-2">
      <label>Curriculum<select className={input} value={curriculum} onChange={event => { setCurriculum(event.target.value); setGrade(event.target.value === "ncv" ? "2" : "10"); setSubject("mathematics"); setTopic(""); }}><option value="caps">CAPS / DBE</option><option value="ieb">IEB</option><option value="ncv">NC(V)</option></select></label>
      <label>{curriculum === "ncv" ? "NC(V) level" : "Grade"}<select className={input} value={grade} onChange={event => { setGrade(event.target.value); if (curriculum !== "ncv" && Number(event.target.value) < 10) setSubject("mathematics"); setTopic(""); }}>
        {(curriculum === "ncv" ? [2,3,4] : [7,8,9,10,11,12]).map(n => <option key={n} value={n}>{curriculum === "ncv" ? "Level" : "Grade"} {n}</option>)}</select></label>
      <label>Subject<select className={input} value={subject} onChange={event => setSubject(event.target.value)}>
        <option value="mathematics">Mathematics</option>{(curriculum === "ncv" || Number(grade) >= 10) && <option value="mathematical-literacy">Mathematical Literacy</option>}</select></label>
      <label>Language<select className={input} value={language} onChange={event => setLanguage(event.target.value)}>
        <option value="en">English</option><option value="af">Afrikaans</option></select></label>
      <label>Curriculum topic<input required maxLength={100} className={input} value={topic} onChange={event => setTopic(event.target.value)} placeholder="e.g. Number Patterns" /></label>
      <button type="submit" disabled={!loaded || busy || active || !topic.trim()} className="rounded-lg bg-[#102952] p-3 font-semibold text-white disabled:opacity-50 sm:col-span-2">
        {busy ? "Requesting…" : active ? "A lesson is being prepared" : "Request a 15-minute lesson"}</button>
    </form>
    {jobs[0] && <p className="text-sm">{jobs[0].videos_remaining} of {jobs[0].videos_limit} new videos available today.</p>}
    {error && <p role="alert" className="text-sm text-red-700">{error}</p>}
    <div aria-live="polite" className="space-y-2">
      {jobs.map(job => <div key={job.generation_id} className="rounded-lg border border-[#dce4ef] p-3">
        <p className="font-semibold">{job.topic.replaceAll("-", " ")} · 15 minutes</p>
        <p className="text-sm">{labels[job.stage] ?? "Checking status"}</p>
        {job.stage === "ready" && job.asset_id && <button type="button" onClick={() => setPlaying(job.asset_id)} className="mt-2 font-semibold underline">Watch private lesson</button>}
        {job.stage === "failed" && <p className="text-sm">No unverified video was published.</p>}
      </div>)}
    </div>
    {playing && <video key={playing} controls playsInline preload="metadata" disablePictureInPicture disableRemotePlayback
      controlsList="nodownload noremoteplayback" onContextMenu={event => event.preventDefault()} src={vaultWatchUrl(playing)} className="w-full rounded-xl bg-[#102952]" />}
  </section>;
}
