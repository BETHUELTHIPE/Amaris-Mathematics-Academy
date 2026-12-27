import type { Metadata } from "next";
import Link from "next/link";
import { resendSchoolCode, verifySchoolPerson } from "@/app/schools/actions";
import { Footer } from "@/components/site/footer";
import { Header } from "@/components/site/header";

export const dynamic = "force-dynamic";
export const metadata: Metadata = { title: "Check your email", robots: { index: false, follow: false } };
const field = "min-h-12 rounded-xl border border-[#cbd6e5] px-4 font-normal";

export default async function VerifySchoolPage({ searchParams }: { searchParams: Promise<{ email?: string; sent?: string; error?: string }> }) {
  const { email = "", sent, error } = await searchParams;
  return <main className="graph-page min-h-screen bg-[#f5f7fb]"><Header /><section className="mx-auto max-w-xl px-5 py-14">
    <div className="rounded-3xl border border-[#dce4ef] bg-white p-7 sm:p-10">
      <h1 className="text-4xl font-semibold tracking-tight">Check your email</h1>
      <p className="mt-4 leading-7 text-[#526781]">Open the link in our email, or type its six-digit code here.</p>
      {sent && <p role="status" className="mt-5 rounded-xl bg-green-50 p-4 text-green-900">If this address needs a code, it is on its way. Look in your spam folder too. If you already have an account, sign in with your password.</p>}
      {error && <p role="alert" className="mt-5 rounded-xl bg-red-50 p-4 text-red-900">{error}</p>}
      <form action={verifySchoolPerson} className="mt-6 grid gap-5">
        <label className="grid gap-2 text-sm font-semibold">Email address<input name="email" type="email" required autoComplete="email" defaultValue={email} className={field} /></label>
        <label className="grid gap-2 text-sm font-semibold">Six-digit code<input name="token" required inputMode="numeric" autoComplete="one-time-code" pattern="[0-9]{6}" maxLength={6} className={field} /></label>
        <button className="min-h-12 rounded-full bg-[#0b2a5b] p-3 font-bold text-white hover:bg-[#123d79]">Continue</button>
        <button formAction={resendSchoolCode} formNoValidate className="min-h-11 font-semibold text-[#1f5bbd]">Send a new code</button>
      </form>
      <Link href="/login?next=/school" className="mt-4 inline-flex min-h-11 items-center text-sm font-semibold text-[#1f5bbd]">Already checked? Sign in</Link>
    </div></section><Footer /></main>;
}
