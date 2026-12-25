"use client";

import { useRef, useState } from "react";
import { Copy, MessageCircle, Share2 } from "lucide-react";
import { academyBrand } from "@/lib/brand";

function buildInvitation() {
  // Shown only after a student uses the chat, so this always runs in the browser, on the website's own address.
  const website = new URL("/", window.location.origin).href;
  return [
    "Know someone who could use a hand with maths? Amaris Mathematics Academy offers online maths tutoring, recorded lessons and exam revision support.",
    `Explore the academy: ${website}`,
    `Register to get started: ${new URL("/register", website).href}`,
    `Questions? WhatsApp Bethuel on ${academyBrand.whatsappDisplay}.`,
  ].join("\n\n");
}

const action = "inline-flex min-h-11 items-center justify-center gap-2 rounded-lg px-3 py-2 text-sm font-semibold";
const primary = `${action} bg-[#0b2a5b] text-white hover:bg-[#17467d]`;
const secondary = `${action} border border-[#aabed9] text-[#14396b] hover:bg-white`;

export function StudentSupportReferral({ eligible }: { eligible: boolean }) {
  const [choice, setChoice] = useState<"pending" | "yes" | "no">("pending");
  const [status, setStatus] = useState("");
  const message = useRef<HTMLTextAreaElement>(null);

  async function copyInvitation() {
    try {
      await navigator.clipboard.writeText(buildInvitation());
      setStatus("Invitation copied.");
    } catch {
      message.current?.focus();
      message.current?.select();
      setStatus("The invitation is selected. Use your device’s copy command.");
    }
  }

  if (!eligible || choice === "no") return null;

  const invitation = buildInvitation();
  const shareOnWhatsApp = new URL("https://wa.me/");
  shareOnWhatsApp.searchParams.set("text", invitation);

  return (
    <aside aria-labelledby="support-referral-heading" className="mx-4 mb-4 rounded-xl border border-[#c8d9ef] bg-[#f3f7fc] p-4 text-[#183452] sm:mx-6">
      {choice === "pending" ? (
        <>
          <h3 id="support-referral-heading" className="flex items-center gap-2 font-semibold text-[#0b2a5b]">
            <Share2 className="size-4 shrink-0" aria-hidden="true" /> Share Amaris
          </h3>
          <p className="mt-2 text-sm leading-6">Would you be willing to share Amaris Mathematics Academy with your family, friends or classmates who might benefit from maths support?</p>
          <div className="mt-3 flex flex-wrap gap-2">
            <button type="button" className={primary} onClick={() => setChoice("yes")}>Yes, show me what to share</button>
            <button type="button" className={secondary} onClick={() => setChoice("no")}>No, thanks</button>
          </div>
        </>
      ) : (
        <>
          <h3 id="support-referral-heading" className="font-semibold text-[#0b2a5b]">Invite someone to learn with Amaris</h3>
          <p role="status" className="mt-2 text-sm leading-6">Thank you for helping others find maths support.</p>
          <label htmlFor="support-referral-message" className="mt-3 block text-sm font-semibold">Ready-to-share invitation</label>
          <textarea
            id="support-referral-message" ref={message} value={invitation} readOnly rows={6}
            className="mt-1 w-full resize-y rounded-lg border border-[#aabed9] bg-white p-3 text-sm leading-6 [overflow-wrap:anywhere]"
          />
          <div className="mt-3 flex flex-wrap gap-2">
            <a className={primary} href={shareOnWhatsApp.href} target="_blank" rel="noopener noreferrer">
              <MessageCircle className="size-4" aria-hidden="true" /> Share on WhatsApp
            </a>
            <button type="button" className={secondary} onClick={() => void copyInvitation()}>
              <Copy className="size-4" aria-hidden="true" /> Copy invitation
            </button>
            <a className={secondary} href={academyBrand.whatsappHref} target="_blank" rel="noopener noreferrer">
              WhatsApp Bethuel · {academyBrand.whatsappDisplay}
            </a>
          </div>
          <p role="status" className="mt-2 text-sm text-[#455975]">{status}</p>
        </>
      )}
    </aside>
  );
}
