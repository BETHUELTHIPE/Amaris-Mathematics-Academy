"use client";

import { useEffect, useId, useState, type FormEvent } from "react";

const route = "/dashboard/ai-math-tutor/guardian";
const statuses = {
  not_set: "No contact saved",
  pending_review: "Not yet verified. No reports will go to this address.",
  authorized: "Contact verified for progress sharing if reporting is enabled.",
  expired: "Verification expired. No reports will go to this address.",
};
type Contact = { status: keyof typeof statuses; email: string | null };
const empty: Contact = { status: "not_set", email: null };

function isContact(value: unknown): value is Contact {
  if (!value || typeof value !== "object" || !("status" in value) || !("email" in value)) return false;
  return typeof value.status === "string" && Object.hasOwn(statuses, value.status) &&
    (value.email === null || typeof value.email === "string");
}

export function GuardianContactPanel() {
  const id = useId();
  const [contact, setContact] = useState<Contact | null>(null);
  const [address, setAddress] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");

  useEffect(() => {
    const controller = new AbortController();
    void fetch(route, { cache: "no-store", signal: controller.signal })
      .then((response) => response.ok ? response.json() as Promise<unknown> : null)
      .then((result) => {
        if (controller.signal.aborted || !isContact(result)) return;
        setContact(result);
        setAddress(result.email ?? "");
      }).catch(() => { /* Keep draft-only contact settings hidden when unavailable. */ });
    return () => controller.abort();
  }, []);

  async function update(method: "PUT" | "DELETE") {
    if (busy) return;
    setBusy(true);
    setError("");
    setNotice("");
    try {
      const response = await fetch(route, {
        method,
        cache: "no-store",
        ...(method === "PUT" ? {
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ email: address.trim() }),
        } : {}),
      });
      if (!response.ok) {
        const result = await response.json().catch(() => null) as { detail?: unknown } | null;
        throw new Error(typeof result?.detail === "string" ? result.detail : "Could not update your contact. Please try again.");
      }
      const result: unknown = method === "DELETE" ? empty : await response.json();
      if (!isContact(result)) throw new Error("Could not confirm the change. Refresh and check your contact.");
      setContact(result);
      setAddress(result.email ?? "");
      setNotice(method === "DELETE" ? "Contact removed. Progress sharing was withdrawn." : "Contact saved.");
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "Could not update your contact. Please try again.");
    } finally {
      setBusy(false);
    }
  }

  function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    void update("PUT");
  }

  if (!contact) return null;

  return <section className="mt-6 rounded-2xl border border-[#dce4ef] bg-white p-5 text-[#0b2347]" aria-labelledby={`${id}-title`}>
    <h2 className="text-lg font-bold" id={`${id}-title`}>Parent or guardian contact</h2>
    <p className="mt-2 text-sm">If you would like to share your learning progress, nominate a parent or guardian. Amaris must verify who may receive it. Entering an email does not give permission to send reports.</p>
    <p className="mt-2 text-sm" role="status">{notice ? `${notice} ` : ""}{statuses[contact.status]}</p>
    <form className="mt-4" onSubmit={save}>
      <label htmlFor={`${id}-email`} className="block text-sm font-semibold">Parent or guardian email</label>
      <input id={`${id}-email`} type="email" autoComplete="off" required maxLength={254} disabled={busy}
        className="mt-2 w-full min-w-0 rounded-lg border border-[#aebed4] bg-white p-3 text-[#0b2347]"
        value={address} onChange={(event) => setAddress(event.target.value)} />
      <div className="mt-3 flex flex-wrap gap-2">
        <button type="submit" disabled={busy} className="min-h-11 rounded-lg bg-[#0b2a5b] px-4 text-sm font-bold text-white disabled:opacity-60">Save contact</button>
        {contact.email ? <button type="button" disabled={busy} onClick={() => void update("DELETE")}
          className="min-h-11 rounded-lg border border-[#aebed4] px-4 text-sm font-semibold text-[#0b2347] disabled:opacity-60">Remove contact</button> : null}
      </div>
      {error ? <p className="mt-3 text-sm text-[#8e1b25]" role="alert">{error}</p> : null}
    </form>
  </section>;
}
