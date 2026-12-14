"use client";

import { useEffect, useRef, useState, type FormEvent } from "react";
import { activityIdPattern } from "@/lib/math-video-progress";

const base = "/dashboard/ai-math-tutor/topics";
const activeStages = new Set(["queued", "checking", "rendering", "verifying", "saving"]);
const states: Record<string, string> = { queued: "Your lesson is queued.", checking: "Checking the curriculum and topic.",
  rendering: "Creating your whiteboard lesson.", verifying: "Checking the finished video.", saving: "Saving your lesson privately.",
  ready: "Your lesson is ready.", failed: "This lesson could not be completed." };
const field = "mt-1 min-h-11 w-full rounded-lg border border-[#aebed4] bg-white px-3 text-[#0b2347]";
const button = "inline-flex min-h-11 items-center rounded-xl bg-[#0b2a5b] px-4 py-2 text-sm font-bold text-white disabled:opacity-60";
type Lesson = { generation_id: string; stage: string; topic: string; grade: number; asset_id: string | null;
  duration_seconds: number | null; lesson_kind: string; max_duration_seconds: number };

function isLesson(value: unknown): value is Lesson {
  if (!value || typeof value !== "object") return false;
  const row = value as Partial<Lesson>;
  return row.lesson_kind === "teach" && typeof row.generation_id === "string"
    && activityIdPattern.test(row.generation_id) && typeof row.topic === "string"
    && typeof row.stage === "string" && Object.hasOwn(states, row.stage) && typeof row.grade === "number";
}

export function TopicTeachingPanel({ initialGrade, initialTopic, onWatch }: {
  initialGrade: string; initialTopic: string; onWatch: (id: string, topic: string) => void;
}) {
  const [pathway, setPathway] = useState<"caps" | "ieb" | "ncv">("caps");
  const [level, setLevel] = useState<number | null>(null);
  const [job, setJob] = useState<Lesson | null>(null);
  const [sending, setSending] = useState(false);
  const [message, setMessage] = useState("");
  const attempt = useRef<{ fingerprint: string; id: string } | null>(null);
  const blocked = sending || !!(job && activeStages.has(job.stage));
  const selected = level ?? (pathway === "ncv" ? 2 : Number(/^grade-(7|8|9|10|11|12)$/.exec(initialGrade)?.[1] ?? 0));
  useEffect(() => {
    const stop = new AbortController();
    fetch(base, { signal: stop.signal, cache: "no-store" }).then(async response => {
      if (!response.ok) return;
      const payload = await response.json() as { items?: unknown[] };
      const lessons = Array.isArray(payload.items) ? payload.items.filter(isLesson) : [];
      if (!stop.signal.aborted) setJob(existing => existing ?? lessons[0] ?? null);
    }).catch(() => undefined);
    return () => stop.abort();
  }, []);

  const liveId = job && activeStages.has(job.stage) ? job.generation_id : null;
  useEffect(() => {
    if (!liveId) return;
    const stop = new AbortController();
    let timer: ReturnType<typeof setTimeout>;
    const deadline = Date.now() + 2 * 60 * 60 * 1000;
    async function check() {
      try {
        const response = await fetch(`${base}/${liveId}`, { signal: stop.signal, cache: "no-store" });
        if (response.ok) {
          const result: unknown = await response.json();
          if (!stop.signal.aborted && isLesson(result) && result.generation_id === liveId) {
            setJob(result);
            if (!activeStages.has(result.stage)) return;
          }
        }
      } catch { /* The durable request can be resumed after a reload. */ }
      if (!stop.signal.aborted && Date.now() < deadline) timer = setTimeout(check, 12000);
    }
    timer = setTimeout(check, 4000);
    return () => { stop.abort(); clearTimeout(timer); };
  }, [liveId]);

  async function requestLesson(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (blocked) return;
    const fields = new FormData(event.currentTarget);
    const topic = String(fields.get("topic") ?? "").trim();
    if (!topic || !selected) return;
    const data = { grade: selected, curriculum: pathway, topic, language: fields.get("language"),
      subject: selected >= 10 || pathway === "ncv" ? fields.get("subject") : "mathematics", lesson_kind: "teach" };
    const fingerprint = JSON.stringify(data);
    if (attempt.current?.fingerprint !== fingerprint) attempt.current = { fingerprint, id: crypto.randomUUID() };
    setSending(true); setMessage("");
    try {
      const response = await fetch(base, { method: "POST", cache: "no-store",
        headers: { "Content-Type": "application/json" }, body: JSON.stringify({ ...data, attempt: attempt.current.id }) });
      const result = await response.json() as { detail?: string };
      if (!response.ok) throw new Error(response.status === 429 ? "You have reached a lesson limit. Try again later." :
        typeof result.detail === "string" ? result.detail : "Check your curriculum, grade and topic, then try again.");
      if (!isLesson(result)) throw new Error("Could not confirm this lesson. Retry to check the same request.");
      setJob(result);
      attempt.current = null;
    } catch (error) {
      setMessage(error instanceof Error ? error.message : "Could not confirm this lesson.");
    } finally { setSending(false); }
  }
  const displayedSeconds = Math.ceil(job?.duration_seconds ?? 0);
  if (displayedSeconds > 900) return <p role="alert">This lesson did not pass the video length check.</p>;
  return <section aria-labelledby="topic-teaching-heading" className="space-y-4 rounded-2xl border border-[#dce4ef] bg-white p-4 sm:p-6">
    <h2 id="topic-teaching-heading" className="text-xl font-bold text-[#0b2347]">Teach me this topic</h2>
    <p className="text-sm text-[#455775]">Get a step-by-step whiteboard lesson for your grade and topic, followed by a practice question. Videos are at most 15 minutes. The narration is AI-generated.</p>
    <form onSubmit={requestLesson}>
      <fieldset disabled={blocked} className="grid gap-3 sm:grid-cols-2">
        <label className="text-sm font-semibold">Curriculum<select value={pathway} onChange={event => {
          setPathway(event.target.value as typeof pathway); setLevel(null);
        }} className={field}><option value="caps">CAPS</option><option value="ieb">IEB</option><option value="ncv">NC(V)</option></select></label>
        <label className="text-sm font-semibold">{pathway === "ncv" ? "Level" : "Grade"}<select required value={selected || ""} onChange={event => setLevel(Number(event.target.value))} className={field}>
          <option value="">Choose your grade</option>{(pathway === "ncv" ? [2, 3, 4] : [7, 8, 9, 10, 11, 12]).map(n => <option value={n} key={n}>{pathway === "ncv" ? "Level" : "Grade"} {n}</option>)}
        </select></label>
        <label className="text-sm font-semibold">Subject<select name="subject" key={`${pathway}:${selected}`} className={field}>
          <option value="mathematics">Mathematics</option>{(selected >= 10 || pathway === "ncv") && <option value="mathematical-literacy">Mathematical Literacy</option>}
        </select></label>
        <label className="text-sm font-semibold">Language<select name="language" className={field}><option value="en">English</option><option value="af">Afrikaans</option></select></label>
        <label className="text-sm font-semibold sm:col-span-2">Topic<input name="topic" required maxLength={100} key={initialTopic} defaultValue={initialTopic} className={field} placeholder="e.g. Number Patterns" /></label>
        <div><button className={button}>{sending ? "Requesting lesson…" : "Create a topic lesson"}</button></div>
      </fieldset>
    </form>
    {message && <p role="alert" className="text-sm text-[#922b22]">{message}</p>}
    {job && <p role="status" className="text-sm text-[#455775]">{job.topic}: {states[job.stage]}{job.duration_seconds ? ` Length: ${Math.floor(displayedSeconds / 60)}:${String(displayedSeconds % 60).padStart(2, "0")}.` : ""}</p>}
    {job?.stage === "ready" && job.asset_id && activityIdPattern.test(job.asset_id) && <button type="button" className={button} onClick={() => onWatch(job.asset_id!, job.topic)}>Watch private lesson</button>}
  </section>;
}

