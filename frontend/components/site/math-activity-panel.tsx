"use client";

import { useEffect, useRef, useState } from "react";
import { MathMarkReviewControl, type MarkReview } from "@/components/site/math-mark-review-control";
import { uploadVaultFile, type VaultItem } from "@/lib/math-tutor-vault";

const path = "/dashboard/ai-math-tutor/activities";
const subjects: Record<string, string> = {
  "caps-mathematics": "CAPS Mathematics",
  "caps-mathematical-literacy": "CAPS Mathematical Literacy",
  "ncv-mathematics": "TVET NC(V) Mathematics",
  "ncv-mathematical-literacy": "TVET NC(V) Mathematical Literacy",
};
const label = (topic: string) => topic.replaceAll("-", " ");
const button = "inline-flex min-h-11 items-center rounded-lg bg-[#0b2a5b] px-4 py-2 font-semibold text-white disabled:opacity-50";
const select = "mt-1 block w-full rounded-lg border border-[#aebed4] bg-white p-2";

type Item = {
  id: string; track: string; level: string; topic: string; status: "open" | "final" | "expired";
  questions?: { number: number; question: string }[];
  started_at: string; deadline_at: string; earned_marks: number | null; possible_marks: number; passed: boolean | null;
  review?: MarkReview;
};
type Choices = Record<string, Record<string, string[]>>;
type TopicMark = {
  track: string; level: string; topic: string; marked: number; met_target: number;
  latest_earned: number; latest_possible: number; latest_met_target: boolean;
};
type TopicProgress = { days: number; topics: TopicMark[] };
type History = { history: Item[]; options: Choices; limit: number; remaining: number; reset_at: string; progress?: TopicProgress };
type Mistake = { number: number; question: string; submitted: number; answer: number; steps: string[] };
type Corrections = { mistakes: Mistake[]; solution_token: string | null };
const held = (item: Item) => item.review?.status === "pending" || item.review?.status === "voided";

async function call<T>(suffix = "", body?: Record<string, string>): Promise<T> {
  const response = await fetch(path + suffix, body ? { method: "POST", cache: "no-store", headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body) } : { cache: "no-store" });
  const parsed = await response.json();
  if (!response.ok) {
    const detail = (parsed as { detail?: unknown } | null)?.detail;
    throw new Error(typeof detail === "string" ? detail : "Could not open class activities. Try again.");
  }
  return parsed as T;
}

function RecentTopicProgress({ progress }: { progress: TopicProgress }) {
  return <section aria-labelledby="recent-topic-progress" className="rounded-xl border border-[#dce4ef] bg-[#f7faff] p-4">
    <h3 id="recent-topic-progress" className="text-lg font-bold">Your topic progress</h3>
    <p className="mt-1 text-sm text-[#3b4d67]">Last {progress.days} South African calendar days. Marks under review or withdrawn aren’t counted.</p>
    {progress.topics.length === 0
      ? <p className="mt-3 text-sm font-semibold">No scored activities to show yet.</p>
      : <ul aria-label="Recent scores by topic" className="mt-3 grid gap-2 sm:grid-cols-2">
        {progress.topics.map(topic => <li className="min-w-0 rounded-lg border border-[#dce4ef] bg-white p-3" key={`${topic.track}:${topic.level}:${topic.topic}`}>
          <p className="text-xs font-semibold text-[#3b4d67]">{subjects[topic.track] ?? topic.track} · {topic.track.startsWith("caps") ? "Grade" : "Level"} {topic.level}</p>
          <h4 className="mt-1 break-words font-bold capitalize">{label(topic.topic)}</h4>
          <p className="mt-1 text-sm font-semibold">Latest score: {topic.latest_earned}/{topic.latest_possible}</p>
          <div aria-hidden="true" className="mt-2 h-2 overflow-hidden rounded-full bg-[#e4edf7]">
            <div className={`h-full rounded-full ${topic.latest_met_target ? "bg-[#22714c]" : "bg-[#966310]"}`}
              style={{ width: `${Math.min(100, 100 * topic.latest_earned / Math.max(1, topic.latest_possible))}%` }} />
          </div>
          <p className="mt-2 text-sm font-bold">{topic.latest_met_target ? "Reached the 80% target" : "More practice recommended"}</p>
          <p className="mt-1 text-xs text-[#3b4d67]">{topic.met_target} of {topic.marked} marked {topic.marked === 1 ? "activity" : "activities"} at target</p>
        </li>)}
      </ul>}
  </section>;
}

export function MathActivityPanel({ onExplain }: { onExplain?: (item: Item, result: Corrections) => void }) {
  const [state, setState] = useState<History | null>(null);
  const [track, setTrack] = useState("");
  const [level, setLevel] = useState("");
  const [topic, setTopic] = useState("");
  const [active, setActive] = useState<Item | null>(null);
  const [marked, setMarked] = useState<Item | null>(null);
  const [corrections, setCorrections] = useState<Corrections | null>(null);
  const [file, setFile] = useState<File | null>(null);
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");
  const [clock, setClock] = useState(0);
  const action = useRef<AbortController | null>(null);
  const ticket = useRef<{ key: string; attempt: string } | null>(null);
  const uploaded = useRef<{ file: File; id: string; activity: string } | null>(null);

  async function refresh(invalidateProgress = false) {
    if (invalidateProgress) setState(previous => previous && { ...previous, progress: undefined });
    const next = await call<History>();
    setState(next);
    setClock(Date.now());
    setActive(next.history.find(item => item.status === "open") ?? null);
  }
  useEffect(() => {
    let mounted = true;
    void call<History>().then(next => {
      if (!mounted) return;
      setState(next);
      setClock(Date.now());
      setActive(next.history.find(item => item.status === "open") ?? null);
    }).catch(caught => { if (mounted) setError(String(caught.message)); });
    const timer = window.setInterval(() => setClock(Date.now()), 1000);
    return () => { mounted = false; window.clearInterval(timer); action.current?.abort(); };
  }, []);

  async function run(work: () => Promise<void>, notice: string) {
    if (busy) return;
    setError("");
    setBusy(notice);
    try { await work(); } catch (caught) {
      setError(caught instanceof Error ? caught.message : "Please try again.");
    } finally { setBusy(""); }
  }

  function begin(values: { track: string; level: string; topic: string }) {
    return run(async () => {
      const key = [values.track, values.level, values.topic].join(":");
      if (ticket.current?.key !== key) ticket.current = { key, attempt: crypto.randomUUID() };
      const started = await call<Item>("", { track: values.track, level: values.level, topic: values.topic, attempt: ticket.current.attempt });
      ticket.current = null;
      setActive(started); setMarked(null); setCorrections(null); setFile(null); uploaded.current = null;
      await refresh();
    }, "Preparing your activity…");
  }

  function submit() {
    if (!file || !active) return;
    return run(async () => {
      if (!["image/jpeg", "image/png", "image/webp"].includes(file.type) || file.size > 8 * 1024 * 1024) {
        throw new Error("Choose a JPEG, PNG or WebP photo up to 8 MB.");
      }
      const controller = new AbortController();
      action.current = controller;
      try {
        let asset: Pick<VaultItem, "id">;
        if (uploaded.current?.file === file && uploaded.current.activity === active.id) asset = uploaded.current;
        else {
          asset = await uploadVaultFile(file, {
            grade: active.track.startsWith("caps") ? "grade-" + active.level : "tvet",
            topic: active.topic, kind: "source", mime: file.type,
          }, controller.signal, setBusy);
          uploaded.current = { file, id: asset.id, activity: active.id };
        }
        setBusy("Reading and marking your answers…");
        const item = await call<Item>("/mark", { activity: active.id, photo: asset.id });
        setMarked(item); setCorrections(null); setFile(null); setActive(null);
        await refresh(true);
      } finally { action.current = null; }
    }, "Saving your photo privately…");
  }

  function openCorrections(item: Item) {
    return run(async () => {
      const result = await call<Corrections>("/corrections", { activity: item.id });
      setMarked(item); setCorrections(result);
    }, "Opening your corrections…");
  }

  function requestReview(item: Item, reason: string) {
    return run(async () => {
      const reviewed = await call<Item>("/review", { activity: item.id, reason });
      setMarked(reviewed); setCorrections(null);
      await refresh(true);
    }, "Requesting an Amaris review…");
  }

  const remainingSeconds = active ? Math.max(0, Math.ceil((Date.parse(active.deadline_at) - clock) / 1000)) : 0;
  const expired = Boolean(active && !remainingSeconds);

  return <section aria-labelledby="class-activity-title" className="space-y-4 rounded-2xl border border-[#dce4ef] bg-white p-4 text-[#0b2347] sm:p-6">
    <div>
      <p className="text-xs font-bold uppercase tracking-wider text-[#245aab]">Practise with your AI tutor</p>
      <h2 id="class-activity-title" className="mt-2 text-2xl font-bold">Class activities</h2>
      <p className="mt-2 text-sm">I’ll give you five questions and up to 12 minutes for each activity. Our practice target is 80%. A lower score is a chance to learn, not a final school mark.</p>
      {state && <p className="mt-2 text-sm font-bold">{state.remaining} of {state.limit} activities left today. Resets at midnight South African time.</p>}
    </div>
    {state && (!active || expired) && <form onSubmit={event => { event.preventDefault(); void begin({ track, level, topic }); }}>
      <fieldset disabled={Boolean(busy)} className="grid gap-3 sm:grid-cols-3">
        <label>Which subject are you studying?
          <select className={select} value={track} onChange={event => { setTrack(event.target.value); setLevel(""); setTopic(""); }} required>
            <option value="">Select a subject</option>
            {Object.keys(state.options).map(key => <option key={key} value={key}>{subjects[key] ?? key}</option>)}
          </select>
        </label>
        <label>What grade or level are you in?
          <select className={select} value={level} onChange={event => { setLevel(event.target.value); setTopic(""); }} required>
            <option value="">Select a grade or level</option>
            {Object.keys(state.options[track] ?? {}).map(key => <option key={key} value={key}>{track.startsWith("caps") ? "Grade " : "NC(V) Level "}{key}</option>)}
          </select>
        </label>
        <label>Which topic are we practising?
          <select className={select} value={topic} onChange={event => setTopic(event.target.value)} required>
            <option value="">Select a topic</option>
            {(state.options[track]?.[level] ?? []).map(key => <option key={key} value={key}>{label(key)}</option>)}
          </select>
        </label>
        <button className={button + " justify-self-start"} disabled={!track || !level || !topic || state.remaining === 0}>Start timed activity</button>
      </fieldset>
    </form>}
    {active && <div className="space-y-3 rounded-xl bg-[#edf4ff] p-4">
      <h3 className="font-bold capitalize">{label(active.topic)}</h3>
      {expired ? <p>Time is up. This attempt will not count as a failing mark.</p> : <>
        <p>Use a black pen. Number each question in your book and clearly circle or underline each final answer. Photograph only this page, without names or contact information.</p>
        <p aria-label="Time remaining" className="tabular-nums font-bold">{Math.floor(remainingSeconds / 60)}:{String(remainingSeconds % 60).padStart(2, "0")} remaining</p>
        <ol className="list-decimal space-y-2 pl-5">{active.questions?.map(item => <li key={item.number}>{item.question}</li>)}</ol>
        <label className="block font-semibold">Upload your handwritten activity
          <input type="file" accept="image/jpeg,image/png,image/webp" className="mt-2 block w-full min-w-0" disabled={Boolean(busy)}
            onChange={event => setFile(event.target.files?.[0] ?? null)} />
        </label>
        <button type="button" className={button} disabled={!file || Boolean(busy)} onClick={submit}>Submit photo for marking</button>
      </>}
    </div>}
    {busy && <p role="status">{busy}</p>}
    {error && <p role="alert" className="rounded-lg bg-[#fff1ee] p-3 text-[#812416]">{error}</p>}
    {!state && error && <button type="button" className={button} disabled={Boolean(busy)}
      onClick={() => void run(refresh, "Loading class activities…")}>Retry loading activities</button>}
    {marked && <div className="space-y-3 rounded-xl bg-[#f4f8f2] p-4">
      <h3 className="font-bold">{held(marked) ? "Original score:" : "Your score:"} {marked.earned_marks}/{marked.possible_marks}</h3>
      {!held(marked) && <p>{marked.passed ? "You reached our 80% practice target. Well done." : "You haven’t reached the practice target yet. Let’s work through the mistakes together, then try fresh questions on the same topic."}</p>}
      <MathMarkReviewControl key={marked.id} review={marked.review} busy={Boolean(busy)} onRequest={reason => requestReview(marked, reason)} />
      {!held(marked) && !corrections && <button type="button" className={button} disabled={Boolean(busy)} onClick={() => openCorrections(marked)}>Now let’s do the corrections</button>}
      {!held(marked) && corrections && <>
        {corrections.mistakes.length ? <ol className="space-y-3">{corrections.mistakes.map(item =>
          <li key={item.number} className="rounded-lg bg-white p-3">
            <p className="font-semibold">Question {item.number}: {item.question}</p>
            <p>I read your final answer as {item.submitted}. The correct answer is {item.answer}.</p>
            <ul className="list-disc pl-5">{item.steps.map(step => <li key={step}>{step}</li>)}</ul>
          </li>)}</ol> : <p>All answers were correct. There are no mistakes to review.</p>}
        {!!corrections.mistakes.length && <p>Would you like me to explain where you made mistakes?</p>}
        <div className="flex flex-wrap items-center gap-3">
          <a className="font-semibold underline" href={path + "/" + marked.id + "/pdf"}>Download your marked PDF</a>
          {corrections.solution_token && onExplain && <button type="button" className={button}
            onClick={() => onExplain(marked, corrections)}>Explain where I made mistakes</button>}
          {(!active || expired) && !marked.passed && <button type="button" className={button} disabled={!state?.remaining || Boolean(busy)}
            onClick={() => begin(marked)}>Try different questions on this topic</button>}
        </div>
      </>}
    </div>}
    {state?.progress && <RecentTopicProgress progress={state.progress} />}
    {state && !state.progress && error && <button type="button" className={button} disabled={Boolean(busy)}
      onClick={() => void run(refresh, "Refreshing your topic progress…")}>Refresh topic progress</button>}
    {!!state?.history.length && <details className="rounded-xl border border-[#dce4ef] p-3">
      <summary className="cursor-pointer font-bold">Your recent activities and marks</summary>
      <ul className="mt-3 space-y-2">{state.history.map(item => <li className="flex flex-wrap items-center justify-between gap-2 text-sm" key={item.id}>
        <span>{new Date(item.started_at).toLocaleDateString("en-ZA")} · {label(item.topic)} · {item.status === "final"
          ? item.earned_marks + "/" + item.possible_marks : item.status === "expired" ? "Time ended, not graded" : "In progress"}</span>
        {item.status === "final" && !held(item) && <button type="button" className="min-h-11 font-semibold underline" onClick={() => openCorrections(item)} disabled={Boolean(busy)}>Review corrections</button>}
        {item.status === "final" && item.id !== marked?.id && <MathMarkReviewControl review={item.review} busy={Boolean(busy)} onRequest={reason => requestReview(item, reason)} />}
      </li>)}</ul>
    </details>}
  </section>;
}
