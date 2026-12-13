"use client";

import { useEffect, useRef, useState } from "react";
import { CalendarDays, Play, Search, Trash2 } from "lucide-react";
import { grades, type VaultItem } from "@/lib/math-tutor-vault";

const api = "/dashboard/ai-math-tutor/vault";
const tz = "Africa/Johannesburg";
const dayKey = new Intl.DateTimeFormat("en-CA", { timeZone: tz, year: "numeric", month: "2-digit", day: "2-digit" });
const dayLabel = new Intl.DateTimeFormat("en-ZA", { timeZone: tz, dateStyle: "long" });
const clock = new Intl.DateTimeFormat("en-ZA", { timeZone: tz, hour: "2-digit", minute: "2-digit", hourCycle: "h23" });
const button = "inline-flex min-h-11 items-center gap-2 rounded-lg border border-[#bdcce0] px-3 text-sm font-semibold focus-visible:outline-2 focus-visible:outline-offset-2 disabled:opacity-60";
const field = "mt-1 min-h-11 w-full min-w-0 rounded-lg border border-[#aebed4] bg-white px-3 text-[#0b2347]";
type Page = { items: VaultItem[]; next_offset: number | null };
type Filter = { topic: string; date: string };

function group(items: VaultItem[]) {
  const groups = new Map<string, { title: string; days: Map<string, VaultItem[]> }>();
  for (const item of items) {
    const key = item.topic.trim().toLocaleLowerCase("en-ZA");
    if (!groups.has(key)) groups.set(key, { title: item.topic, days: new Map() });
    const days = groups.get(key)!.days;
    const day = dayKey.format(new Date(item.created_at));
    days.set(day, [...(days.get(day) ?? []), item]);
  }
  // Preserve the API's newest-first order within each topic and date.
  return Array.from(groups.values());
}

export function MathVideoLibrary({ revision, onWatch, onDelete }: {
  revision: number;
  onWatch: (item: VaultItem) => void;
  onDelete: (id: string) => void;
}) {
  const [draft, setDraft] = useState<Filter>({ topic: "", date: "" });
  const [filter, setFilter] = useState<Filter>({ topic: "", date: "" });
  const [offset, setOffset] = useState(0);
  const [reload, setReload] = useState(0);
  const [data, setData] = useState<Page | null>(null);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(true);
  const [notice, setNotice] = useState("");
  const [confirm, setConfirm] = useState<VaultItem | null>(null);
  const [deleting, setDeleting] = useState(false);
  const [deleteError, setDeleteError] = useState("");
  const dialog = useRef<HTMLDialogElement>(null);
  const opener = useRef<HTMLButtonElement | null>(null);
  const input = useRef<HTMLInputElement>(null);
  const submittedDelete = useRef(false);

  useEffect(() => {
    const controller = new AbortController();
    const params = new URLSearchParams({ kind: "lesson", offset: String(offset) });
    if (filter.topic) params.set("q", filter.topic);
    if (filter.date) params.set("date", filter.date);
    setLoading(true);
    setError("");
    async function load() {
      try {
        const result = await fetch(`${api}?${params}`, {
          signal: AbortSignal.any([controller.signal, AbortSignal.timeout(15_000)]), cache: "no-store",
        });
        if (!result.ok) throw new Error("Could not load your saved videos.");
        const value = await result.json() as Page;
        if (!Array.isArray(value.items)) throw new Error("Invalid library response.");
        if (!controller.signal.aborted) {
          setData({ items: value.items.filter(item => item.kind === "lesson"), next_offset: value.next_offset });
        }
      } catch {
        if (!controller.signal.aborted) {
          setData(null);
          setError("Could not load your saved videos. Please try again.");
        }
      } finally {
        if (!controller.signal.aborted) setLoading(false);
      }
    }
    void load();
    return () => controller.abort();
  }, [filter, offset, reload, revision]);

  useEffect(() => {
    if (confirm && !dialog.current?.open) dialog.current?.showModal();
    else if (!confirm && dialog.current?.open) dialog.current.close();
  }, [confirm]);

  async function remove() {
    if (!confirm || submittedDelete.current) return;
    submittedDelete.current = true;
    const selected = confirm;
    setDeleting(true);
    setDeleteError("");
    let removed = false;
    try {
      const response = await fetch(`${api}/${selected.id}`, {
        method: "DELETE", cache: "no-store", signal: AbortSignal.timeout(45_000),
      });
      if (response.status !== 204) throw new Error("Delete not confirmed.");
      removed = true;
      setData(previous => previous ? { ...previous, items: previous.items.filter(item => item.id !== selected.id) } : null);
      onDelete(selected.id);
      setConfirm(null);
      setOffset(0);
      setReload(value => value + 1);
      setNotice(`Deleted video: ${selected.topic}.`);
    } catch {
      setDeleteError("The deletion could not be confirmed. Try again. Your original upload and marks are unchanged.");
    } finally {
      submittedDelete.current = false;
      setDeleting(false);
      if (removed) requestAnimationFrame(() => input.current?.focus());
    }
  }

  function cancel() {
    if (submittedDelete.current) return;
    setConfirm(null);
    requestAnimationFrame(() => opener.current?.focus());
  }

  return <section aria-labelledby="saved-math-videos" className="space-y-4">
    <div>
      <div className="text-xs font-bold uppercase tracking-wider text-[#245aab]">Your private video shelf</div>
      <h3 id="saved-math-videos" className="text-xl font-bold text-[#0b2347]">Saved videos</h3>
      <p className="mt-1 text-sm text-[#455775]">Find a lesson by topic or date. Times are shown in South African time (SAST).</p>
    </div>
    <form role="search" aria-label="Search saved maths videos" className="grid gap-3 rounded-xl border border-[#dce4ef] bg-[#f5f9ff] p-3 sm:grid-cols-[minmax(0,1fr)_minmax(0,11rem)_auto] sm:items-end"
      onSubmit={event => { event.preventDefault(); setFilter({ topic: draft.topic.trim(), date: draft.date }); setOffset(0); setNotice(""); }}>
      <label className="min-w-0 text-sm font-semibold">Search by topic
        <input className={field} ref={input} type="search" value={draft.topic} placeholder="e.g. Number patterns" maxLength={100}
          onChange={event => setDraft(value => ({ ...value, topic: event.target.value }))} />
      </label>
      <label className="min-w-0 text-sm font-semibold">Video date
        <input className={field} type="date" value={draft.date} onChange={event => setDraft(value => ({ ...value, date: event.target.value }))} />
      </label>
      <button className={button + " bg-[#0b2a5b] text-white"} type="submit"><Search size={16} aria-hidden="true" />Search</button>
      {(filter.topic || filter.date) && <button type="button" className="justify-self-start rounded px-1 text-sm font-semibold text-[#245aab] underline"
        onClick={() => { const empty = { topic: "", date: "" }; setDraft(empty); setFilter(empty); setOffset(0); setNotice(""); }}>Clear filters</button>}
    </form>
    <p role="status" className={notice ? "text-sm font-semibold text-[#246249]" : "sr-only"}>{notice}</p>
    {error && <p role="alert" className="text-sm text-[#812416]">{error} <button type="button" className="underline" onClick={() => setReload(value => value + 1)}>Try again</button></p>}
    <div aria-busy={loading} className="space-y-3">
      {loading ? <p className="text-sm text-[#455775]">Loading your videos…</p>
        : data?.items.length === 0 ? <p className="rounded-xl bg-[#f5f9ff] p-3 text-sm text-[#455775]">
          {filter.topic || filter.date ? "No videos match this search." : "Your finished whiteboard and correction videos will appear here."}</p>
          : group(data?.items ?? []).map(({ title, days }) => <article key={title} className="rounded-xl border border-[#dce4ef] p-3">
            <h4 className="break-words text-base font-bold text-[#0b2347]">{title}</h4>
            {Array.from(days.entries()).map(([day, items]) => <div key={day} className="mt-3">
              <h5 className="flex items-center gap-2 text-sm font-semibold text-[#455775]"><CalendarDays size={16} aria-hidden="true" />{dayLabel.format(new Date(items[0].created_at))}</h5>
              <ul className="mt-1 divide-y divide-[#e3eaf2] rounded-lg bg-[#f5f9ff] px-2">
                {items.map(item => <li key={item.id} className="flex flex-wrap items-center justify-between gap-2 py-2">
                  <p className="text-sm text-[#0b2347]"><time dateTime={item.created_at} className="font-semibold tabular-nums">{clock.format(new Date(item.created_at))} SAST</time>
                    <span> · {grades.find(([code]) => code === item.grade)?.[1] ?? "Maths lesson"}</span></p>
                  <div className="flex flex-wrap gap-2">
                    <button type="button" className={button + " bg-white"} onClick={() => onWatch(item)}><Play size={15} aria-hidden="true" />Watch privately</button>
                    <button type="button" className={button + " bg-white text-[#8b2828]"} onClick={event => {
                      opener.current = event.currentTarget; setNotice(""); setDeleteError(""); setConfirm(item);
                    }}><Trash2 size={15} aria-hidden="true" />Delete video</button>
                  </div>
                </li>)}
              </ul>
            </div>)}
          </article>)}
    </div>
    {!loading && data && (offset > 0 || data.next_offset !== null) && <nav aria-label="Saved video pages" className="flex flex-wrap items-center gap-3">
      <button className={button} type="button" disabled={offset === 0} onClick={() => setOffset(value => Math.max(0, value - 40))}>Newer videos</button>
      <p className="text-sm text-[#455775]">Page {Math.floor(offset / 40) + 1}</p>
      <button className={button} type="button" disabled={data.next_offset === null}
        onClick={() => { if (data.next_offset !== null) setOffset(data.next_offset); }}>Older videos</button>
    </nav>}
    <dialog ref={dialog} aria-labelledby="delete-maths-video" className="m-auto w-[min(92vw,28rem)] max-w-full rounded-xl border border-[#dce4ef] bg-white p-5 text-[#0b2347] shadow-xl backdrop:bg-[#0b2347]/60"
      onCancel={event => { event.preventDefault(); cancel(); }}>
      <h4 id="delete-maths-video" className="text-lg font-bold">Delete this video?</h4>
      <p className="mt-2 break-words text-sm"><strong>{confirm?.topic}</strong> will no longer be playable. Your uploaded activity and marks will stay. Deleting does not restore a daily video slot.</p>
      {deleteError && <p role="alert" className="mt-2 text-sm text-[#812416]">{deleteError}</p>}
      <div className="mt-4 flex flex-wrap justify-end gap-2">
        <button type="button" className={button} autoFocus disabled={deleting} onClick={cancel}>Keep video</button>
        <button type="button" className={button + " bg-[#8b2828] text-white"} disabled={deleting} onClick={remove}>{deleting ? "Deleting…" : "Delete permanently from my library"}</button>
      </div>
    </dialog>
  </section>;
}
