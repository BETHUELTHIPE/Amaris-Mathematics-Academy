import type { Metadata } from "next";
import Link from "next/link";
import { Footer } from "@/components/site/footer";
import { Header } from "@/components/site/header";
import { welcomePage } from "@/lib/student-welcome";
import { PasswordForm } from "./password-form";

export const dynamic = "force-dynamic";
export const metadata: Metadata = {
  title: "Open your student account",
  robots: { index: false, follow: false },
  // The address of this page is private, so other websites never get it. Our own site must: without it, a form sent
  // before the scripts have loaded is refused.
  referrer: "same-origin",
};

export default async function WelcomePage({ params }: { params: Promise<{ token: string }> }) {
  const { token } = await params;
  const learner = await welcomePage(token).catch(() => undefined);
  return <main className="min-h-screen bg-[#f5f7fb] text-[#0b2347]">
    <Header />
    <section className="mx-auto max-w-xl px-5 py-10 sm:py-16">
      <div className="rounded-3xl border border-[#dce4ef] bg-white p-6 sm:p-10">
        {!learner ? <>
          <h1 className="text-3xl font-semibold tracking-tight">{learner === null ? "This link does not work any more" : "This page is not available right now"}</h1>
          <p className="mt-4 leading-7 text-[#455775]">{learner === null
            ? <>If you already chose a password, <Link href="/login" className="font-semibold text-[#1f5bbd] underline">sign in</Link>. If not, use the newest email from us, or ask your school to send it again.</>
            : "Please try again in a few minutes."}</p>
        </> : <>
          <h1 className="text-3xl font-semibold tracking-tight [overflow-wrap:anywhere]">Welcome, {learner.name}</h1>
          <p className="mt-3 leading-7 text-[#455775]">{learner.school} registered you with Amaris Mathematics Academy. Choose a password to open your account.</p>
          <dl className="mt-6 grid gap-4 rounded-2xl bg-[#eef4fd] p-5 sm:grid-cols-2">
            {[["Student number", learner.student_number], ["Grade or level", learner.level]].map(([label, value]) =>
              <div key={label}><dt className="text-sm text-[#455775]">{label}</dt><dd className="text-lg font-bold tabular-nums">{value}</dd></div>)}
            <div className="min-w-0 sm:col-span-2"><dt className="text-sm text-[#455775]">You sign in with</dt><dd className="font-bold [overflow-wrap:anywhere]">{learner.email}</dd></div>
          </dl>
          <PasswordForm token={token} email={learner.email} />
        </>}
      </div>
    </section>
    <Footer />
  </main>;
}
