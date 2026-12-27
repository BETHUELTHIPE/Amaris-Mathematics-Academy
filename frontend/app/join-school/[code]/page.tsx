import type { Metadata } from "next";
import Link from "next/link";
import { joinSchool } from "./actions";
import { Footer } from "@/components/site/footer";
import { Header } from "@/components/site/header";
import { whatSchoolsNeverSee, whatSchoolsSee } from "@/components/site/school-sharing";
import { getStudentIdentity, requireVerifiedStudent } from "@/lib/auth";
import { schoolForCode } from "@/lib/student-api";

export const dynamic = "force-dynamic";
export const metadata: Metadata = { title: "Join your school", robots: { index: false, follow: false }, referrer: "same-origin" };

const primary = "inline-flex min-h-12 w-full items-center justify-center rounded-full bg-[#0b2a5b] px-6 py-3 font-bold text-white hover:bg-[#123d79] sm:w-fit";
const secondary = "inline-flex min-h-12 w-full items-center justify-center rounded-full border border-[#aebed4] px-6 py-3 font-semibold text-[#0b2347] hover:bg-[#f1f5fa] sm:w-fit";

export default async function JoinSchoolPage({ params, searchParams }: { params: Promise<{ code: string }>; searchParams: Promise<{ error?: string }> }) {
  const [{ code }, { error }] = await Promise.all([params, searchParams]);
  const path = `/join-school/${encodeURIComponent(code.slice(0, 20))}`;
  const signedIn = await getStudentIdentity();
  if (signedIn) await requireVerifiedStudent(path);
  const school = signedIn ? await schoolForCode(code.slice(0, 20)).catch(() => undefined) : null;

  return <main className="min-h-screen bg-[#f5f7fb]"><Header />
    <section className="mx-auto max-w-2xl px-5 py-16"><div className="rounded-3xl border border-[#dce4ef] bg-white p-7 sm:p-10">
      {!signedIn ? <>
        <h1 className="text-3xl font-semibold text-[#07152d]">Join your school on Amaris</h1>
        <p className="mt-4 leading-7 text-[#526781]">Your school uses Amaris to follow its learners’ progress in mathematics. Sign in first. If you are new, create your account and then open your school’s link again.</p>
        <div className="mt-7 flex flex-wrap gap-3">
          <Link href={`/login?next=${encodeURIComponent(path)}`} className={primary}>Sign in</Link>
          <Link href="/register" className={secondary}>Create an account</Link>
        </div>
      </> : school ? <>
        <h1 className="text-3xl font-semibold text-[#07152d]">Share your progress with {school.school}?</h1>
        <p className="mt-2 text-[#526781]">{school.place}</p>
        {error && <p role="alert" className="mt-5 rounded-xl border border-red-200 bg-red-50 p-4 text-sm text-red-900">{error}</p>}
        <p className="mt-5 leading-7 text-[#263852]">Your school and its teachers will see {whatSchoolsSee}.</p>
        <p className="mt-3 leading-7 text-[#263852]">They will never see {whatSchoolsNeverSee}. You can stop at any time in your learning profile.</p>
        <form action={joinSchool} className="mt-6 grid gap-5">
          <input type="hidden" name="code" value={code.slice(0, 20)} />
          <label className="flex items-start gap-3 rounded-xl bg-[#f5f7fb] p-4 text-sm leading-6 text-[#263852]">
            <input name="agree" type="checkbox" required className="mt-1 size-5 shrink-0 accent-[#1f5bbd]" />
            <span>I agree. If I am under 18, my parent or guardian knows about this and agrees too.</span>
          </label>
          <div className="flex flex-wrap gap-3"><button className={primary}>Share my progress</button><Link href="/dashboard" className={secondary}>Not now</Link></div>
        </form>
      </> : <>
        <h1 className="text-3xl font-semibold text-[#07152d]">{school === null ? "This link does not work any more" : "This page is not available right now"}</h1>
        <p className="mt-4 leading-7 text-[#526781]">{school === null ? "Ask your school for its newest link." : "Please try again in a few minutes."}</p>
        <Link href="/dashboard" className={`${secondary} mt-7`}>Go to your dashboard</Link>
      </>}
    </div></section><Footer /></main>;
}
