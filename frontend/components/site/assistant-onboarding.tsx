"use client";

import { useEffect, useRef, useState, type FormEvent } from "react";

export type AssistantDiscovery =
  | { kind: "courses" }
  | { kind: "topics"; programme: "" | "caps" | "ieb" | "ncv"; level: string; subject: string };

export type AssistantTurn = { id: string; question: string; answer: string; actions?: string[]; discovery?: AssistantDiscovery };
export type AssistantState = {
  ready: boolean;
  email: string;
  first_name: string;
  surname: string;
  south_african: boolean | null;
  province: string;
  consent_version: string;
  turns: AssistantTurn[];
  older: string | null;
};

const provinces = [
  "Eastern Cape", "Free State", "Gauteng", "KwaZulu-Natal", "Limpopo",
  "Mpumalanga", "North West", "Northern Cape", "Western Cape",
];

const fieldStyle = "min-h-11 w-full rounded-xl border border-[#cdd8e7] bg-white px-3 text-sm";

export function AssistantOnboarding({
  profile, onDone,
}: { profile: AssistantState; onDone: () => void }) {
  const [southAfrican, setSouthAfrican] = useState(
    profile.south_african === null ? "" : profile.south_african ? "yes" : "no",
  );
  const [province, setProvince] = useState(profile.province);
  const pending = useRef<AbortController | null>(null);
  useEffect(() => () => pending.current?.abort(), []);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (pending.current) return;
    const controller = new AbortController();
    pending.current = controller;
    const { signal } = controller;
    const data = new FormData(event.currentTarget);
    setSaving(true);
    setError("");
    try {
      const response = await fetch("/api/assistant?action=onboarding", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          first_name: data.get("first_name"),
          surname: data.get("surname"),
          email: profile.email,
          south_african: southAfrican === "yes",
          province: southAfrican === "yes" ? province : "",
          accept_terms: data.has("accept_terms"),
          accept_disclaimer: data.has("accept_disclaimer"),
          consent_version: profile.consent_version,
        }),
        signal,
      });
      if (signal.aborted) return;
      if (response.ok) {
        onDone();
      } else {
        const failure = await response.json().catch(() => null);
        const fieldErrors = failure && typeof failure === "object"
          ? Object.values(failure).flat().filter((value) => typeof value === "string")
          : [];
        setError(fieldErrors?.join(" ") || "Could not save your profile. Please try again.");
      }
    } catch {
      if (!signal.aborted) setError("Could not save your profile. Please try again.");
    } finally {
      pending.current = null;
      if (!signal.aborted) setSaving(false);
    }
  }

  return (
    <form onSubmit={submit} className="min-h-0 flex-1 space-y-3 overflow-y-auto bg-[#f5f7fb] px-5 py-4 text-[#0a1b36]">
      <h2 className="text-lg font-bold">Set up your private chat</h2>
      <p className="text-xs leading-5 text-[#526781]">Your conversation is saved to this account so you can continue it after signing in again.</p>
      <div className="grid grid-cols-2 gap-2">
        <label className="grid gap-1 text-xs font-semibold">First name
          <input name="first_name" autoComplete="given-name" defaultValue={profile.first_name} required maxLength={80} className={fieldStyle} />
        </label>
        <label className="grid gap-1 text-xs font-semibold">Surname
          <input name="surname" autoComplete="family-name" defaultValue={profile.surname} required maxLength={80} className={fieldStyle} />
        </label>
      </div>
      <label className="grid gap-1 text-xs font-semibold">Verified email
        <input type="email" name="email" readOnly value={profile.email} className={fieldStyle} />
      </label>
      <label className="grid gap-1 text-xs font-semibold">Are you South African?
        <select name="south_african" value={southAfrican} onChange={(e) => setSouthAfrican(e.target.value)} required className={fieldStyle}>
          <option value="">Select an answer</option><option value="yes">Yes</option><option value="no">No</option>
        </select>
      </label>
      {southAfrican === "yes" && (
        <label className="grid gap-1 text-xs font-semibold">Province
          <select name="province" value={province} onChange={(e) => setProvince(e.target.value)} required className={fieldStyle}>
            <option value="">Choose your province</option>
            {provinces.map((item) => <option key={item}>{item}</option>)}
          </select>
        </label>
      )}
      <p id="assistant-disclaimer" className="rounded-xl bg-white p-3 text-xs leading-5 text-[#526781]">
        AI answers may be wrong or out of date. Check important information with the academy. Messages and voice transcripts may be processed by AI or browser speech providers. Do not share passwords, verification codes, card details or other sensitive information.
      </p>
      <label className="flex items-start gap-2 text-sm">
        <input name="accept_terms" type="checkbox" required className="mt-1 size-4 shrink-0" />
        <span>I accept the <a href="/terms" target="_blank" rel="noreferrer" className="font-semibold text-[#1f5bbd] underline">Terms of Use</a> (opens in a new tab).</span>
      </label>
      <label className="flex items-start gap-2 text-sm">
        <input name="accept_disclaimer" aria-describedby="assistant-disclaimer" type="checkbox" required className="mt-1 size-4 shrink-0" />
        <span>I accept the AI disclaimer above.</span>
      </label>
      <a href="/privacy" target="_blank" rel="noreferrer" className="block text-xs font-semibold text-[#1f5bbd] underline">Privacy policy (opens in a new tab)</a>
      {error && <p role="alert" className="text-sm text-[#9c2b20]">{error}</p>}
      <button type="submit" disabled={saving} className="min-h-11 w-full rounded-xl bg-[#0b2a5b] px-4 text-sm font-semibold text-white disabled:opacity-60">
        {saving ? "Saving…" : "Continue to Amaris Assistant"}
      </button>
    </form>
  );
}
