"use client";

import { useRef, useState } from "react";
import { secondary } from "@/components/school/workspace-styles";

/** The school's own link for learners. Where copying is not allowed, the text is selected instead. */
export function CopyLink({ link }: { link: string }) {
  const input = useRef<HTMLInputElement>(null);
  const [said, setSaid] = useState("");

  async function copy() {
    input.current?.select();
    try {
      await navigator.clipboard.writeText(link);
      setSaid("Copied.");
    } catch {
      setSaid("Press and hold the link to copy it.");
    }
  }

  return <div className="grid gap-2 sm:grid-cols-[minmax(0,1fr)_auto]">
    <input ref={input} readOnly value={link} aria-label="Link for learners" onFocus={event => event.currentTarget.select()}
      className="min-h-12 w-full min-w-0 rounded-xl border border-[#cbd6e5] bg-[#f8fafc] px-4 text-sm text-[#0b2347]" />
    <button type="button" onClick={copy} className={secondary}>Copy link</button>
    <span role="status" className="text-sm font-semibold text-[#126854] empty:hidden">{said}</span>
  </div>;
}
