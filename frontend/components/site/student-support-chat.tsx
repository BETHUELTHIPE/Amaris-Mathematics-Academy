"use client";

import { type FormEvent, useEffect, useRef, useState } from "react";
import Link from "next/link";
import { Mail, MessageSquareText, Phone, Send, Trash2 } from "lucide-react";
import { StudentSupportReferral } from "./student-support-referral";

type Kind = "complaint" | "suggestion";
type Outcome = "satisfied" | "unhappy";
type Turn = {
  id: string;
  kind: Kind;
  message: string;
  reply: string;
  question: string;
  outcome: Outcome | "";
  closing?: string;
  created_at: string;
};
type History = {
  generation: string;
  turns: Turn[];
  older: string | null;
  contact: { phone: string; tel: string; email: string };
};

const endpoint = "/api/student-support";
const secondary = "inline-flex min-h-11 items-center justify-center gap-2 rounded-lg border border-[#aabed9] px-3 py-2 text-sm font-semibold text-[#14396b] hover:bg-[#edf4ff] disabled:opacity-50";
const primary = "inline-flex min-h-11 items-center justify-center gap-2 rounded-lg bg-[#0b2a5b] px-4 py-2 text-sm font-bold text-white hover:bg-[#17467d] disabled:opacity-55";
const dateFormat = new Intl.DateTimeFormat("en-ZA", { dateStyle: "medium", timeStyle: "short", timeZone: "Africa/Johannesburg" });

async function readSupport<T>(response: Response): Promise<T> {
  const data = await response.json();
  if (!response.ok) {
    const detail = data && typeof data === "object" && "detail" in data ? data.detail : null;
    throw new Error(typeof detail === "string" ? detail : "Check the form and try again.");
  }
  return data as T;
}

export function StudentSupportChat({ studentName }: { studentName: string | null }) {
  const [history, setHistory] = useState<History | null>(null);
  const [kind, setKind] = useState<Kind>("complaint");
  const [draft, setDraft] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState("");
  const [confirmClear, setConfirmClear] = useState(false);
  const [notice, setNotice] = useState("");
  const messages = useRef<HTMLDivElement>(null);
  const retry = useRef<{ draft: string; kind: Kind; id: string } | null>(null);

  useEffect(() => {
    const controller = new AbortController();
    void fetch(endpoint, { cache: "no-store", signal: controller.signal })
      .then(readSupport<History>)
      .then(setHistory)
      .catch((failure: Error) => { if (!controller.signal.aborted) setError(failure.message); });
    return () => controller.abort();
  }, []);

  const latestTurn = history?.turns.at(-1);
  const latest = latestTurn?.id;
  useEffect(() => {
    const pane = messages.current;
    if (pane) pane.scrollTop = pane.scrollHeight;
  }, [latest]);

  async function reload(older = false) {
    if (busy) return;
    setBusy(older ? "Loading earlier messages…" : "Loading your chat…");
    setError("");
    try {
      const suffix = older && history?.older ? `?before=${encodeURIComponent(history.older)}` : "";
      const result = await readSupport<History>(await fetch(endpoint + suffix, { cache: "no-store" }));
      setHistory(older && history?.generation === result.generation
        ? { ...result, turns: [...result.turns, ...history.turns] }
        : result);
      if (!older) retry.current = null;
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : "Your chat could not be loaded.");
    } finally {
      setBusy("");
    }
  }

  async function write<T>(data: Record<string, string>, progress: string, apply: (result: T) => void) {
    if (!history || busy) return;
    setBusy(progress);
    setError("");
    setNotice("");
    try {
      const result = await readSupport<T>(await fetch(endpoint, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ ...data, generation: history.generation }),
      }));
      apply(result);
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : "Your request could not be completed.");
    } finally {
      setBusy("");
    }
  }

  function updateTurn(turn: Turn) {
    setHistory((current) => {
      if (!current) return current;
      const present = current.turns.some((row) => row.id === turn.id);
      return { ...current, turns: present ? current.turns.map((row) => row.id === turn.id ? turn : row) : [...current.turns, turn] };
    });
  }

  function send(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!history || !draft.trim() || busy) return;
    const message = draft.trim();
    if (retry.current?.draft !== message || retry.current.kind !== kind) {
      retry.current = { draft: message, kind, id: crypto.randomUUID() };
    }
    void write<{ turn: Turn }>(
      { action: "send", kind, message, request_id: retry.current.id },
      "Amaris is preparing a reply…",
      ({ turn }) => {
        updateTurn(turn);
        setDraft("");
        setNotice(kind === "suggestion" ? "Suggestion saved." : "Complaint and reply saved.");
        retry.current = null;
      },
    );
  }

  function giveFeedback(turn: Turn, outcome: Outcome) {
    void write<{ turn: Turn }>(
      { action: "feedback", request_id: turn.id, outcome }, "Saving your response…",
      (result) => {
        updateTurn(result.turn);
        setNotice(outcome === "unhappy" ? "Your response is saved. The admin’s contact details are below." : "Thank you for confirming.");
      },
    );
  }

  function clear() {
    void write<History>({ action: "clear" }, "Clearing your chat…", (result) => {
      setHistory(result);
      setDraft("");
      retry.current = null;
      setConfirmClear(false);
      setNotice("Your chat history has been cleared.");
    });
  }

  return (
    <section aria-labelledby="support-chat-heading" className="overflow-hidden rounded-2xl border border-[#d5e2f2] bg-white">
      <header className="flex flex-wrap items-center justify-between gap-3 border-b border-[#e0e9f5] px-4 py-4 sm:px-6">
        <div className="flex min-w-0 items-center gap-3">
          <MessageSquareText aria-hidden="true" className="size-9 shrink-0 rounded-lg bg-[#edf4ff] p-2 text-[#154677]" />
          <h2 id="support-chat-heading" className="min-w-0 text-xl font-semibold text-[#0b2a5b] [overflow-wrap:anywhere]">
            {studentName ? `Welcome, ${studentName}` : "Welcome"}
          </h2>
        </div>
        <button type="button" className={secondary} disabled={!history?.turns.length || !!busy} onClick={() => setConfirmClear(true)}>
          <Trash2 aria-hidden="true" className="size-4" /> Clear chat
        </button>
      </header>

      {confirmClear && (
        <div className="border-b border-[#efd6a0] bg-[#fff8e9] px-4 py-4 sm:px-6">
          <p className="font-semibold text-[#382510]">Permanently delete all your messages and replies in this box?</p>
          <div className="mt-3 flex flex-wrap gap-2">
            <button type="button" className={primary} onClick={clear} disabled={!!busy}>Yes, clear chat</button>
            <button type="button" className={secondary} onClick={() => setConfirmClear(false)} disabled={!!busy}>Keep chat</button>
          </div>
        </div>
      )}
      <div className="mx-4 mt-4 rounded-lg bg-[#f3f7fc] p-3 text-sm leading-6 text-[#344d70] sm:mx-6">
        AI helps draft replies. Your conversation is saved for you and academy admins to review.
        Keep passwords, verification codes and card details out of the chat.
        <div className="flex flex-wrap gap-x-4 font-semibold">
          <Link href="/payment-policy" className="underline underline-offset-2">Payment policy</Link>
          <Link href="/working-policy" className="underline underline-offset-2">How we work</Link>
        </div>
      </div>

      <div ref={messages} aria-label="Support conversation history" tabIndex={0} className="max-h-[55vh] min-h-40 space-y-5 overflow-y-auto px-4 py-5 sm:px-6">
        {history?.older && <button type="button" className={secondary} onClick={() => void reload(true)} disabled={!!busy}>Load earlier messages</button>}
        {!history && !error && <p role="status" className="text-sm text-[#455975]">Loading your chat…</p>}
        {history && !history.turns.length && <p className="text-sm leading-6 text-[#455975]">Choose Complaint or Suggestion and write your message below.</p>}
        {history?.turns.map((turn) => (
          <article key={turn.id} className="space-y-3">
            <div className="ml-auto w-fit max-w-[94%] rounded-2xl rounded-br-sm bg-[#12396c] px-4 py-3 text-white sm:max-w-[84%]">
              <p className="text-xs font-semibold text-[#dceaff]">{turn.kind === "complaint" ? "Your complaint" : "Your suggestion"} · {dateFormat.format(new Date(turn.created_at))}</p>
              <p className="mt-1 whitespace-pre-wrap text-sm leading-6 [overflow-wrap:anywhere]">{turn.message}</p>
            </div>
            <div className="w-fit max-w-[96%] rounded-2xl rounded-bl-sm border border-[#dae6f5] bg-[#f5f8fc] px-4 py-3 text-[#183452] sm:max-w-[88%]">
              <p className="text-xs font-bold text-[#17467b]">Amaris AI support</p>
              <p className="mt-1 whitespace-pre-wrap text-sm leading-6 [overflow-wrap:anywhere]">{turn.reply}</p>
              {turn.question && <p className="mt-3 text-sm font-semibold">{turn.question}</p>}
              {turn.question && !turn.outcome && (
                <div className="mt-2 flex flex-wrap gap-2">
                  <button type="button" className={secondary} disabled={!!busy} onClick={() => giveFeedback(turn, "satisfied")}>Yes, I’m happy</button>
                  <button type="button" className={secondary} disabled={!!busy} onClick={() => giveFeedback(turn, "unhappy")}>I’m still unhappy</button>
                </div>
              )}
              {turn.outcome === "unhappy" && history && (
                <div className="mt-3 border-t border-[#c4d6ed] pt-3">
                  <p className="text-sm leading-6">Please call or email the academy admin so a person can help you with your concern.</p>
                  <div className="mt-2 flex flex-wrap gap-x-4 gap-y-1 text-sm font-bold text-[#123e76]">
                    <a className="inline-flex min-h-11 items-center gap-2 underline" href={`tel:${history.contact.tel}`}><Phone aria-hidden="true" className="size-4 shrink-0" />{history.contact.phone}</a>
                    <a className="inline-flex min-h-11 max-w-full items-center gap-2 underline [overflow-wrap:anywhere]" href={`mailto:${history.contact.email}`}><Mail aria-hidden="true" className="size-4 shrink-0" /><span className="min-w-0">{history.contact.email}</span></a>
                  </div>
                </div>
              )}
              {turn.closing && <p className="mt-3 text-sm leading-6">{turn.closing}</p>}
            </div>
          </article>
        ))}
      </div>

      <StudentSupportReferral
        key={history?.generation}
        eligible={Boolean(latestTurn?.closing && (latestTurn.kind === "suggestion" || latestTurn.outcome === "satisfied"))}
      />

      <form onSubmit={send} className="border-t border-[#e0e9f5] px-4 py-4 sm:px-6">
        <div className="flex flex-wrap items-center gap-3">
          <label className="text-sm font-semibold text-[#183452]" htmlFor="support-kind">I want to submit</label>
          <select id="support-kind" value={kind} disabled={!!busy} onChange={(event) => setKind(event.target.value as Kind)} className="min-h-11 rounded-lg border border-[#aabed9] bg-white px-3 text-sm text-[#183452]">
            <option value="complaint">A complaint</option>
            <option value="suggestion">A suggestion</option>
          </select>
        </div>
        <label htmlFor="support-message" className="mt-3 block text-sm font-semibold text-[#183452]">Your message</label>
        <textarea
          id="support-message" rows={3} maxLength={1200} value={draft}
          onChange={(event) => setDraft(event.target.value)}
          placeholder={kind === "complaint" ? "Tell us what happened and what would help." : "Tell us what you’d like us to improve."}
          disabled={!history || !!busy}
          className="mt-1 w-full resize-y rounded-lg border border-[#aabed9] p-3 text-sm text-[#183452] focus-visible:ring-2 focus-visible:ring-[#245eb2]"
        />
        <div className="mt-2 flex flex-wrap items-center justify-between gap-2">
          <button type="submit" className={primary} disabled={!history || !draft.trim() || !!busy}><Send aria-hidden="true" className="size-4" /> Send {kind}</button>
          <p role="status" className="text-sm text-[#455975]">{busy || notice}</p>
        </div>
        {error && <div className="mt-3 flex flex-wrap items-center gap-3"><p role="alert" className="text-sm text-[#8b2533]">{error}</p><button className={secondary} type="button" onClick={() => void reload()} disabled={!!busy}>Reload chat</button></div>}
      </form>
    </section>
  );
}
