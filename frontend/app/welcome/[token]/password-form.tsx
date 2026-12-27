"use client";

import Link from "next/link";
import { useActionState } from "react";
import { field, primary } from "@/components/school/workspace-styles";
import { choosePassword, type WelcomeState } from "./actions";

const start: WelcomeState = { problem: "" };

export function PasswordForm({ token, email }: { token: string; email: string }) {
  const [state, action, pending] = useActionState(choosePassword, start);
  if (state.exists) return <p role="alert" className="mt-6 rounded-xl border border-[#cbd6e5] bg-[#f5f7fb] p-4 leading-7">
    You already have an account with this email address. <Link href="/login" className="font-semibold text-[#1f5bbd] underline">Sign in</Link> with your own password, or <Link href="/forgot-password" className="font-semibold text-[#1f5bbd] underline">choose a new one</Link>.
  </p>;
  return <form action={action} className="mt-6 grid gap-5">
    <input type="hidden" name="token" value={token} />
    {/* Lets the browser save the password with the right address. */}
    <input type="email" name="email" value={email} readOnly autoComplete="username" hidden />
    <label className="grid gap-2 text-sm font-semibold">Choose a password
      <input name="password" type="password" required minLength={12} maxLength={72} autoComplete="new-password" aria-describedby="password-help" className={field} />
      <span id="password-help" className="font-normal leading-6 text-[#526781]">Use 12 or more characters with a capital letter, a small letter, a number and a symbol.</span></label>
    <label className="grid gap-2 text-sm font-semibold">Type the password again
      <input name="confirmPassword" type="password" required minLength={12} maxLength={72} autoComplete="new-password" className={field} /></label>
    <label className="flex items-start gap-3 rounded-xl bg-[#f5f7fb] p-4 text-sm leading-6">
      <input name="terms" type="checkbox" required className="mt-1 size-5 shrink-0 accent-[#1f5bbd]" />
      <span>I accept the <Link href="/terms" className="underline">Terms</Link> and <Link href="/privacy" className="underline">Privacy Policy</Link>. If I am under 18, I asked my parent or guardian.</span>
    </label>
    {state.problem && <p role="alert" className="rounded-xl border border-red-200 bg-red-50 p-4 text-sm text-red-900">{state.problem}</p>}
    <button disabled={pending} className={`${primary} w-full disabled:opacity-60`}>{pending ? "Opening your account…" : "Open my account"}</button>
  </form>;
}
