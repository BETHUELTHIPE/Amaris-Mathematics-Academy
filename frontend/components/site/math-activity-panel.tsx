"use client";

import { useEffect, useRef, useState } from "react";
import { MathMarkReviewControl, type MarkReview } from "@/components/site/math-mark-review-control";
import { classJourney, type ActivityWorkflow } from "@/lib/math-class-journey";
import { correctionActiveStages, serverCorrectionProgress, videoProgressCopy } from "@/lib/math-video-progress";
import { uploadVaultFile, type VaultItem } from "@/lib/math-tutor-vault";

const path = "/dashboard/ai-math-tutor/activities";
const subjects: Record<string, string> = {
  "caps-mathematics": "CAPS Mathematics",
  "caps-mathematical-literacy": "CAPS Mathematical Literacy",
  "ieb-mathematics": "IEB Mathematics",
  "ieb-mathematical-literacy": "IEB Mathematical Literacy",
  "ncv-mathematics": "TVET NC(V) Mathematics",
  "ncv-mathematical-literacy": "TVET NC(V) Mathematical Literacy",
};
/** The vault grade key for an activity's track and level. */
export function activityGrade(track: string, level: string) {
  return track.startsWith("ncv-") ? "ncv-level-" + level : "grade-" + level;
}
const levelName = (track: string) => track.startsWith("ncv-") ? "NC(V) Level" : "Grade";
const label = (topic: string) => topic.replaceAll("-", " ");
const button = "inline-flex min-h-11 items-center rounded-lg bg-[#0b2a5b] px-4 py-2 font-semibold text-white disabled:opacity-50";
const select = "mt-1 block w-full rounded-lg border border-[#aebed4] bg-white p-2";

type Item = {
  id: string; track: string; level: string; topic: string; status: "open" | "final" | "expired";
  questions?: { number: number; question: string; source?: { year: number; paper_number: number | "X" | "Y"; question_number: string; paper_title: string } }[];
  started_at: string; deadline_at: string; earned_marks: number | null; possible_marks: number; passed: boolean | null;
  review?: MarkReview;
  marked_at?: string | null;
  corrections_at?: string | null;
  workflow?: ActivityWorkflow;
};
type Choices = Record<string, Record<string, string[]>>;
type TopicMark = {
  track: string; level: string; topic: string; marked: number; met_target: number;
  latest_earned: number; latest_possible: number; latest_met_target: boolean;
};
type TopicProgress = { days: number; topics: TopicMark[] };
type History = { history: Item[]; options: Choices; limit: number; remaining: number; reset_at: string; progress?: TopicProgress; verified_correction_enabled?: boolean };
type Mistake = { number: number; question: string; submitted: number; answer: number; steps: string[]; provenance?: { memo_title: string; year: number; paper_number: number | "X" | "Y"; question_number: string } };

function ProgressiveCorrection({ item }: { item: Mistake }) {
  const [step, setStep] = useState(0);
  const finished = step === item.steps.length;
  return <li className="rounded-lg bg-white p-3 space-y-2">
    <p className="font-semibold">Question {item.number}: {item.question}</p>
    <p>I read your final answer as {item.submitted}.</p>
    {item.provenance && <p className="text-xs">Source: {item.provenance.memo_title} · {item.provenance.year} Paper {item.provenance.paper_number}, Q{item.provenance.question_number}</p>}
    <div aria-live="polite">{finished ? <p className="font-semibold">Correct answer: {item.answer}</p> : <p>Step {step + 1} of {item.steps.length}: {item.steps[step]}</p>}</div>
    <div className="flex gap-3"><button type="button" className={button} disabled={step === 0} onClick={() => setStep(v => v - 1)}>Previous step</button><button type="button" className={button} disabled={finished} onClick={() => setStep(v => v + 1)}>{step + 1 === item.steps.length ? "Show answer" : "Next step"}</button></div>
  </li>;
}
type Corrections = { mistakes: Mistake[]; solution_token: string | null; activity?: Item };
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
  const [filter, setFilter] = useState<"all" | "target" | "practice">("all");
  const reached = progress.topics.filter(topic => topic.latest_met_target).length;
  const practice = progress.topics.length - reached;
  const attempts = progress.topics.reduce((total, topic) => total + topic.marked, 0);
  const shown = progress.topics.filter(topic => filter === "all" || topic.latest_met_target === (filter === "target"));
  const group = [
    ["all", "All topics"],
    ["target", "At target"],
    ["practice", "Practise next"],
  ] as const;
  return <section aria-labelledby="recent-topic-progress" className="rounded-2xl border border-[#dce4ef] bg-[#f7faff] p-4 sm:p-5">
    <p className="text-xs font-bold uppercase tracking-wider text-[#245aab]">Your practice in numbers</p>
    <h3 id="recent-topic-progress" className="mt-1 text-xl font-bold">Your topic progress</h3>
    <p className="mt-1 text-sm text-[#3b4d67]">Last {progress.days} South African calendar days. Marks under review or withdrawn aren’t counted.</p>
    {progress.topics.length === 0
      ? <p className="mt-3 text-sm font-semibold">No scored activities to show yet.</p>
      : <>
        <dl className="mt-4 grid grid-cols-3 gap-2">
          {[[attempts, "Marked activities"], [reached, "Topics at target"], [practice, "Topics to practise"]].map(([value, name]) =>
            <div key={name} className="min-w-0 rounded-lg bg-white px-2 py-3 sm:px-3">
              <dt className="text-xs font-semibold leading-4 text-[#3b4d67]">{name}</dt>
              <dd className="mt-1 text-lg font-bold tabular-nums sm:text-2xl">{value}</dd>
            </div>)}
        </dl>
        <div role="group" aria-label="Filter topic progress" className="mt-4 flex flex-wrap gap-2">
          {group.map(([key, name]) => <button key={key} type="button" aria-pressed={filter === key}
            className={`min-h-11 rounded-full border px-3 text-sm font-semibold ${filter === key ? "border-[#0b2a5b] bg-[#0b2a5b] text-white" : "border-[#aebed4] bg-white text-[#0b2347]"}`}
            onClick={() => setFilter(key)}>{name}</button>)}
        </div>
        <figure className="mt-3">
          <figcaption className="mb-2 text-sm font-semibold text-[#3b4d67]">Latest marks by topic · marker at the 80% practice target</figcaption>
          {shown.length ? <ul aria-label="Recent scores by topic" className="space-y-2">
            {shown.map(topic => <li className="min-w-0 rounded-lg border border-[#dce4ef] bg-white p-3" key={`${topic.track}:${topic.level}:${topic.topic}`}>
              <p className="text-xs font-semibold text-[#3b4d67]">{subjects[topic.track] ?? topic.track} · {levelName(topic.track)} {topic.level}</p>
              <div className="mt-1 flex flex-wrap justify-between gap-x-3 gap-y-1">
                <h4 className="break-words font-bold capitalize">{label(topic.topic)}</h4>
                <p className="text-sm font-semibold tabular-nums">Latest score: {topic.latest_earned}/{topic.latest_possible}</p>
              </div>
              <div aria-hidden="true" className="relative mt-2 h-2.5 overflow-hidden rounded-full bg-[#e4edf7]">
                <div className={`h-full rounded-full ${topic.latest_met_target ? "bg-[#22714c]" : "bg-[#966310]"}`}
                  style={{ width: `${Math.max(0, Math.min(100, 100 * topic.latest_earned / Math.max(1, topic.latest_possible)))}%` }} />
                <span className="absolute inset-y-0 left-[80%] w-0.5 bg-[#0b2347]" />
              </div>
              <p className="mt-2 text-sm font-bold">{topic.latest_met_target ? "Reached the 80% target" : "More practice recommended"}</p>
              <p className="mt-1 text-xs text-[#3b4d67]">{topic.met_target} of {topic.marked} marked {topic.marked === 1 ? "activity" : "activities"} at target</p>
            </li>)}
          </ul> : <p className="py-2 text-sm">No topics match this filter yet.</p>}
        </figure>
      </>}
  </section>;
}

const journeyStatus = {
  done: ["Done", "bg-[#dff3e6] text-[#235940]"],
  current: ["Next", "bg-[#dce9fd] text-[#153f79]"],
  waiting: ["Waiting", "bg-[#ecf0f6] text-[#3b4d67]"],
  optional: ["Optional", "bg-[#f3eaff] text-[#573381]"],
  paused: ["Paused", "bg-[#f9ebde] text-[#734112]"],
} as const;

function ActivityJourney({ item, video, expired }: { item: Item | null; video: boolean; expired: boolean }) {
  const timeline = classJourney(item, video, expired);
  const id = item?.id;
  const previous = useRef<{ id: string | undefined; states: string[] } | null>(null);
  const [announcement, setAnnouncement] = useState("");
  const signature = JSON.stringify(timeline);
  useEffect(() => {
    const steps = JSON.parse(signature) as ReturnType<typeof classJourney>;
    const prior = previous.current;
    previous.current = { id, states: steps.map(step => step.state) };
    if (prior && prior.id === id) {
      const completed = steps.filter((step, i) => step.state === "done" && prior.states[i] !== "done");
      if (completed.length) setAnnouncement(completed.map(step => step.message).join(" "));
    } else if (prior && !prior.id && id) {
      setAnnouncement("Your activity questions are ready.");
    } else {
      setAnnouncement("");
    }
  }, [id, signature]);
  return <section aria-labelledby="math-activity-journey" className="rounded-2xl border border-[#dce4ef] bg-[#f7faff] p-4 sm:p-5">
    <p className="text-xs font-bold uppercase tracking-wider text-[#245aab]">From first question to feedback</p>
    <h3 id="math-activity-journey" className="mt-1 text-xl font-bold">Your activity journey</h3>
    <p className="mt-1 text-sm text-[#3b4d67]">{item ? <>Showing: <strong>{label(item.topic)}</strong></> : "The tracker updates as you work."}</p>
    <p role="status" aria-live="polite" aria-atomic="true" className={announcement ? "mt-3 rounded-lg bg-[#eaf6ee] p-3 text-sm font-semibold text-[#173d2a]" : "sr-only"}>{announcement}</p>
    <ol className="mt-4 grid gap-2 sm:grid-cols-2 xl:grid-cols-3">
      {timeline.map((step, index) => <li key={step.title} className="min-w-0 rounded-lg border border-[#dce4ef] bg-white p-3">
        <div className="flex items-start gap-2">
          <span aria-hidden="true" className="shrink-0 rounded-full bg-[#0b2a5b] px-2 py-1 text-xs font-bold text-white">STEP {index + 1}</span>
          <h4 className="min-w-0 flex-1 text-sm font-bold leading-5">{step.title}</h4>
        </div>
        <p className="mt-2 text-sm leading-5 text-[#3b4d67]">{step.message}</p>
        <span className={`mt-2 inline-flex rounded-full px-2 py-1 text-xs font-bold ${journeyStatus[step.state][1]}`}>{journeyStatus[step.state][0]}</span>
      </li>)}
    </ol>
  </section>;
}

export function MathActivityPanel({ onExplain, videoRevision = 0 }: {
  onExplain?: (item: Item, result: Corrections, verifiedCorrectionEnabled: boolean) => void;
  videoRevision?: number;
}) {
  const [state, setState] = useState<History | null>(null);
  const [track, setTrack] = useState("");
  const [level, setLevel] = useState("");
  const [topic, setTopic] = useState("");
  const [active, setActive] = useState<Item | null>(null);
  const [marked, setMarked] = useState<Item | null>(null);
  const [corrections, setCorrections] = useState<Corrections | null>(null);
  const [file, setFile] = useState<File | null>(null);
  const [busy, setBusy] = useState("");
  const [feedback, setFeedback] = useState("");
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
    setMarked(current => current ? next.history.find(item => item.id === current.id) ?? current : null);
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

  useEffect(() => {
    if (!videoRevision) return;
    let mounted = true;
    void call<History>().then(next => {
      if (!mounted) return;
      setState(next);
      setMarked(current => current ? next.history.find(item => item.id === current.id) ?? current : null);
    }).catch(() => { /* Keep the last confirmed status; reopening refreshes the workflow. */ });
    return () => { mounted = false; };
  }, [videoRevision]);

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
      setActive(started); setMarked(null); setCorrections(null); setFile(null); setFeedback("Your activity is ready. Grab your book and a black pen."); uploaded.current = null;
      await refresh();
    }, "Preparing your activity…");
  }

  function confirmWriting(item: Item) {
    return run(async () => {
      const updated = await call<Item>("/writing", { activity: item.id });
      setActive(updated);
      setFeedback("You’ve started writing. Take it one question at a time.");
    }, "Updating your activity…");
  }

  function submit() {
    if (!active || (!file && !active.workflow?.photo_id)) return;
    return run(async () => {
      const controller = new AbortController();
      action.current = controller;
      try {
        let photo = active.workflow?.photo_id ?? null;
        if (!photo && file) {
          if (!["image/jpeg", "image/png", "image/webp"].includes(file.type) || file.size > 8 * 1024 * 1024) {
            throw new Error("Choose a JPEG, PNG or WebP photo up to 8 MB.");
          }
          let asset: Pick<VaultItem, "id">;
          if (uploaded.current?.file === file && uploaded.current.activity === active.id) asset = uploaded.current;
          else {
            asset = await uploadVaultFile(file, {
              grade: activityGrade(active.track, active.level),
              topic: active.topic, kind: "source", mime: file.type,
            }, controller.signal, setBusy);
            uploaded.current = { file, id: asset.id, activity: active.id };
          }
          photo = asset.id;
          if (active.workflow) {
            const accepted = await call<Item>("/submission", { activity: active.id, photo });
            setActive(accepted);
            setFile(null);
            setFeedback(accepted.workflow?.submitted_on_time === true
              ? "Nice work! Your photo uploaded successfully and arrived on time."
              : "Your photo uploaded successfully and is saved privately.");
          }
        }
        if (!photo) return;
        setBusy("Reading and marking your answers…");
        const item = await call<Item>("/mark", { activity: active.id, photo });
        setMarked(item); setCorrections(null); setFile(null); setActive(null);
        setFeedback(item.workflow?.submitted_on_time === true
          ? "Well done for submitting on time! Your mark is ready. Let’s look at your feedback."
          : "Your practice mark is ready. Let’s look at your feedback.");
        await refresh(true);
      } finally { action.current = null; }
    }, "Preparing your submission…");
  }

  function openCorrections(item: Item, openVideo = false) {
    return run(async () => {
      const result = await call<Corrections>("/corrections", { activity: item.id });
      setMarked(previous => result.activity?.id === item.id ? result.activity : previous?.id === item.id ? previous : item); setCorrections(result);
      setFeedback("Your feedback is ready below.");
      if (openVideo && result.solution_token && onExplain) onExplain(result.activity ?? item, result, state?.verified_correction_enabled === true);
      await refresh();
    }, "Opening your corrections…");
  }

  function requestReview(item: Item, reason: string) {
    return run(async () => {
      const reviewed = await call<Item>("/review", { activity: item.id, reason });
      setMarked(reviewed); setCorrections(null); setFeedback("");
      await refresh(true);
    }, "Requesting an Amaris review…");
  }

  const remainingSeconds = active ? Math.max(0, Math.ceil((Date.parse(active.deadline_at) - clock) / 1000)) : 0;
  const expired = Boolean(active && !remainingSeconds && !active.workflow?.submitted_at);
  const tracked = active ?? marked ?? state?.history[0] ?? null;
  const openVideos = onExplain ? (state?.history ?? []).flatMap(item => {
    if (held(item) || item.status !== "final") return [];
    const status = serverCorrectionProgress(item.workflow);
    return status && status.stage !== "interrupted" && (status.stage === "ready" || correctionActiveStages.has(status.stage))
      ? [{ item, status }] : [];
  }).slice(0, 3) : [];

  return <section aria-labelledby="class-activity-title" className="space-y-4 rounded-2xl border border-[#dce4ef] bg-white p-4 text-[#0b2347] sm:p-6">
    <div>
      <p className="text-xs font-bold uppercase tracking-wider text-[#245aab]">Practise with your AI tutor</p>
      <h2 id="class-activity-title" className="mt-2 text-2xl font-bold">Class activities</h2>
      <p className="mt-2 text-sm">I’ll give you five verified past-paper questions from your grade and topic, and up to 12 minutes to write. Our practice target is 80%. A lower score is a chance to learn, not a final school mark.</p>
      {state && <p className="mt-2 text-sm font-bold">{state.remaining} of {state.limit} activities left today. Resets at midnight South African time.</p>}
    </div>
    {tracked?.status === "final" && !marked && !held(tracked) && <button type="button" className={button} disabled={Boolean(busy)}
      onClick={() => openCorrections(tracked)}>Open feedback for this activity</button>}
    {state && (!active || !remainingSeconds) && <form onSubmit={event => { event.preventDefault(); void begin({ track, level, topic }); }}>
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
            {Object.keys(state.options[track] ?? {}).map(key => <option key={key} value={key}>{levelName(track)} {key}</option>)}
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
      {active.workflow?.photo_id ? <>
        <p>Your uploaded photo is saved privately. You don’t need to upload it again.</p>
        <button type="button" className={button} disabled={Boolean(busy)} onClick={submit}>Mark my saved photo</button>
      </> : expired ? <p>Time is up. This attempt will not count as a failing mark.</p> : <>
        <p>Use a black pen. Number each question in your book and clearly circle or underline each final answer. Photograph only this page, without names or contact information.</p>
        <p aria-label="Time remaining" className="tabular-nums font-bold">{Math.floor(remainingSeconds / 60)}:{String(remainingSeconds % 60).padStart(2, "0")} remaining</p>
        {active.workflow && !active.workflow.writing_at && <button type="button" className={button} disabled={Boolean(busy)}
          onClick={() => confirmWriting(active)}>I’m writing in my book</button>}
        <ol className="list-decimal space-y-2 pl-5">{active.questions?.map(item => <li key={item.number}>{item.question}{item.source && <span className="block text-xs">{item.source.paper_title} · {item.source.year} Paper {item.source.paper_number}, Q{item.source.question_number}</span>}</li>)}</ol>
        <label className="block font-semibold">Upload your handwritten activity
          <input type="file" accept="image/jpeg,image/png,image/webp" className="mt-2 block w-full min-w-0" disabled={Boolean(busy)}
            onChange={event => setFile(event.target.files?.[0] ?? null)} />
        </label>
        <button type="button" className={button} disabled={!file || Boolean(busy)} onClick={submit}>Submit photo for marking</button>
      </>}
    </div>}
    <div role="status" aria-live="polite" className="space-y-2">
      {feedback && <p className="rounded-lg bg-[#e9f5ed] p-3 text-sm font-semibold text-[#235940]">{feedback}</p>}
      {busy && <p>{busy}</p>}
    </div>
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
          <ProgressiveCorrection key={`${marked.id}:${item.number}`} item={item} />)}</ol> : <p>All answers were correct. There are no mistakes to review.</p>}
        {!!corrections.mistakes.length && <p>Would you like me to explain where you made mistakes?</p>}
        <div className="flex flex-wrap items-center gap-3">
          <a className="font-semibold underline" href={path + "/" + marked.id + "/pdf"}>Download your marked PDF</a>
          {corrections.solution_token && onExplain && <button type="button" className={button}
            onClick={() => onExplain(marked, corrections, state?.verified_correction_enabled === true)}>Explain where I made mistakes</button>}
          {(!active || expired) && !marked.passed && <button type="button" className={button} disabled={!state?.remaining || Boolean(busy)}
            onClick={() => begin(marked)}>Try different questions on this topic</button>}
        </div>
      </>}
    </div>}
    <ActivityJourney item={tracked} video={Boolean(onExplain)} expired={expired} />
    {openVideos.length > 0 && <section aria-labelledby="class-correction-videos" className="rounded-xl border border-[#d5e3f5] bg-[#f7faff] p-4">
      <h3 id="class-correction-videos" className="font-bold">Your recent correction videos</h3>
      <ul className="mt-2 space-y-2">{openVideos.map(({ item, status }) => <li key={item.id}
        className="flex flex-wrap items-center justify-between gap-2 rounded-lg bg-white px-3 py-2">
        <p className="min-w-0 text-sm [overflow-wrap:anywhere]"><strong className="capitalize">{label(item.topic)}</strong>
          <span className="block text-[#455775]">{videoProgressCopy(status).title}</span></p>
        <button type="button" disabled={Boolean(busy)} onClick={() => openCorrections(item, true)}
          className="min-h-11 font-semibold underline">{status.stage === "ready" ? "Open correction video" : "Track correction video"}</button>
      </li>)}</ul>
    </section>}
    {state?.progress && <RecentTopicProgress progress={state.progress} />}
    {state && !state.progress && error && <button type="button" className={button} disabled={Boolean(busy)}
      onClick={() => void run(refresh, "Refreshing your topic progress…")}>Refresh topic progress</button>}
    {!!state?.history.length && <details className="rounded-xl border border-[#dce4ef] p-3">
      <summary className="cursor-pointer font-bold">Your recent activities and marks</summary>
      <ul className="mt-3 space-y-2">{state.history.map(item => <li className="flex flex-wrap items-center justify-between gap-2 text-sm" key={item.id}>
        <span>{new Date(item.started_at).toLocaleDateString("en-ZA")} · {label(item.topic)} · {item.status === "final"
          ? item.earned_marks + "/" + item.possible_marks : item.status === "expired" ? "Time ended, not graded" : "In progress"}</span>
        {item.status === "open" && item.workflow?.photo_id && item.id !== active?.id && !remainingSeconds &&
          <button type="button" className="min-h-11 font-semibold underline" disabled={Boolean(busy)} onClick={() => {
            setActive(item); setMarked(null); setCorrections(null); setFile(null); setFeedback("");
          }}>Resume saved photo</button>}
        {item.status === "final" && !held(item) && <button type="button" className="min-h-11 font-semibold underline" onClick={() => openCorrections(item)} disabled={Boolean(busy)}>Review corrections</button>}
        {item.status === "final" && item.id !== marked?.id && <MathMarkReviewControl review={item.review} busy={Boolean(busy)} onRequest={reason => requestReview(item, reason)} />}
      </li>)}</ul>
    </details>}
  </section>;
}
