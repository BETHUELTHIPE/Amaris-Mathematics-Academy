"use client";

import { useState } from "react";

export type MarkReview = { status: "pending" | "confirmed" | "voided"; staff_note: string };

export function MathMarkReviewControl({ review, busy, onRequest }: {
  review: MarkReview | undefined;
  busy: boolean;
  onRequest: (reason: string) => Promise<void>;
}) {
  const [reason, setReason] = useState("");
  if (review) {
    const label = review.status === "pending" ? "Mark under review"
      : review.status === "voided" ? "Mark withdrawn" : "Mark confirmed by Amaris";
    return <div className="space-y-1 rounded-lg border border-[#dce4ef] bg-white p-3 text-sm" role="status">
      <p className="font-semibold">{label}</p>
      {review.status === "pending" && <p>This mark will not count in progress reports while Amaris checks your work.</p>}
      {review.status === "voided" && <p>This mark will not count. You can practise again within your daily limit.</p>}
      {review.staff_note && <p className="break-words">{review.staff_note}</p>}
    </div>;
  }
  return <details className="rounded-lg border border-[#dce4ef] bg-white p-3">
    <summary className="cursor-pointer font-semibold underline">Ask Amaris to check this mark</summary>
    <form className="mt-3 space-y-2" onSubmit={event => { event.preventDefault(); if (!busy) void onRequest(reason.trim()); }}>
      <label className="block text-sm font-semibold">
        What do you think was misread?
        <textarea className="mt-1 block w-full rounded-lg border border-[#aebed4] p-2" rows={3}
          value={reason} required minLength={5} maxLength={600} disabled={busy}
          placeholder="Example: On question 2, I wrote 14, not 4."
          onChange={(event) => setReason(event.target.value)} />
      </label>
      <p className="text-sm">Please don’t include names, contact details or other personal information.</p>
      <button type="submit" disabled={busy || reason.trim().length < 5}
        className="min-h-11 rounded-lg bg-[#0b2a5b] px-3 py-2 font-semibold text-white disabled:opacity-50">
        Request a review
      </button>
    </form>
  </details>;
}
