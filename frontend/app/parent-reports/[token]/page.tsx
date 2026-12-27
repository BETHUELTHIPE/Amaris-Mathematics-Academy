import type { Metadata } from "next";
import Link from "next/link";
import { Footer } from "@/components/site/footer";
import { Header } from "@/components/site/header";
import { parentPage } from "@/lib/parent-reports";
import { answerParentReports } from "./actions";

export const dynamic = "force-dynamic";
export const metadata: Metadata = {
  title: "Progress reports for parents",
  robots: { index: false, follow: false },
  // The address of this page is private, so other websites never get it. Our own site must: without it, a form sent
  // before the scripts have loaded is refused.
  referrer: "same-origin",
};

const errors: Record<string, string> = {
  tick: "Tick the box to say that you agree.",
  saving: "Your answer could not be saved. Please try again shortly.",
};
const primary = "min-h-12 w-full rounded-full bg-[#0b2a5b] px-6 py-3 font-bold text-white hover:bg-[#123d79] sm:w-fit";
const secondary = "min-h-12 w-full rounded-full border border-[#aebed4] px-6 py-3 font-semibold text-[#0b2347] hover:bg-[#f1f5fa] sm:w-fit";

export default async function ParentReportsPage({ params, searchParams }: {
  params: Promise<{ token: string }>; searchParams: Promise<{ error?: string }>;
}) {
  const { token } = await params;
  const { error } = await searchParams;
  const page = await parentPage(token).catch(() => undefined);

  const agree = page && <form action={answerParentReports} className="mt-7 grid gap-5">
    <input type="hidden" name="token" value={token} />
    <label className="flex items-start gap-3 rounded-xl bg-[#f5f7fb] p-4 text-sm leading-6 text-[#263852]">
      <input name="guardian" type="checkbox" required className="mt-1 size-5 shrink-0 accent-[#1f5bbd]" />
      <span>I am the parent or guardian of {page.student}, or the person they chose, and I agree to get their progress reports.</span>
    </label>
    <button type="submit" name="answer" value="agree" className={primary}>{page.status === "stopped" ? "Start the reports again" : "Yes, send me the reports"}</button>
  </form>;
  const refuse = (label: string) => <form action={answerParentReports} className="mt-4">
    <input type="hidden" name="token" value={token} />
    <button type="submit" name="answer" value="stop" className={secondary}>{label}</button>
  </form>;

  return <main className="min-h-screen bg-[#f5f7fb]">
    <Header />
    <section className="mx-auto max-w-2xl px-5 py-16">
      <div className="rounded-3xl border border-[#dce4ef] bg-white p-7 shadow-sm sm:p-10">
        <p className="eyebrow">For parents and guardians</p>
        {error && <p role="alert" className="mt-5 rounded-xl border border-red-200 bg-red-50 p-4 text-sm text-red-900">{errors[error] ?? errors.saving}</p>}
        {!page ? <>
          <h1 className="mt-4 text-3xl font-semibold text-[#07152d]">{page === null ? "This link does not work any more" : "This page is not available right now"}</h1>
          <p className="mt-4 text-sm leading-7 text-[#526781]">{page === null
            ? <>The student may have given a different address. Use the link in our newest email, or <Link href="/contact" className="font-semibold text-[#1f5bbd] underline">contact us</Link>.</>
            : "Please try again in a few minutes."}</p>
        </> : page.status === "confirmed" ? <>
          <h1 className="mt-4 text-3xl font-semibold text-[#07152d]">You get {page.student}’s progress reports</h1>
          <p className="mt-4 text-sm leading-7 text-[#526781]">Thank you, {page.parent}. We email you a report every two weeks, on a Monday morning. Every report has a link back to this page.</p>
          {refuse("Stop the reports")}
        </> : page.status === "stopped" ? <>
          <h1 className="mt-4 text-3xl font-semibold text-[#07152d]">You do not get progress reports</h1>
          <p className="mt-4 text-sm leading-7 text-[#526781]">We will not email you about {page.student}. You can start the reports again here.</p>
          {agree}
        </> : <>
          <h1 className="mt-4 text-3xl font-semibold text-[#07152d]">Get {page.student}’s progress reports</h1>
          <p className="mt-4 text-sm leading-7 text-[#526781]">Dear {page.parent}, {page.student} is a student at Amaris Mathematics Academy. Every two weeks we can email you a report with their live classes, attendance, homework, marks, course progress, lessons and payments. You can stop at any time.</p>
          {agree}
          {refuse("No, do not send reports")}
        </>}
      </div>
    </section>
    <Footer />
  </main>;
}
