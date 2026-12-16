import type { Metadata } from "next";
import Link from "next/link";
import { StudentCurriculumFields } from "@/components/site/student-curriculum-fields";
import { StudentDashboardShell } from "@/components/site/student-dashboard-shell";
import { requireVerifiedStudent } from "@/lib/auth";
import { getStudentCurriculum } from "@/lib/student-api";
import { curriculumDisplay } from "@/lib/student-curriculum";
import { selectStudentCurriculum } from "./actions";

export const dynamic = "force-dynamic";
export const metadata: Metadata = { title: "Learning profile", robots: { index: false, follow: false } };

export default async function LearningProfile({ searchParams }: { searchParams: Promise<{ error?: string }> }) {
  await requireVerifiedStudent("/dashboard/learning-profile");
  const scope = await getStudentCurriculum().catch(() => undefined);
  const { error } = await searchParams;

  return <StudentDashboardShell active="overview" title="Learning profile" description="Your saved curriculum and level determine the learning materials you can access.">
    <section className="grid gap-4 rounded-2xl border border-[#dce4ef] bg-white p-5">
      {scope === undefined ? <p role="alert">Your learning profile is temporarily unavailable. Refresh this page to check again.</p>
        : scope ? <>
          <p className="text-lg font-semibold text-[#0b2347]">{curriculumDisplay(scope)}</p>
          <p>Contact Amaris if your grade or curriculum needs to be corrected.</p>
          <Link className="w-fit font-semibold text-[#1f5bbd] underline" href="/contact">Contact support</Link>
        </> : <>
          {error && <p role="alert" className="text-[#9b2525]">{error}</p>}
          <p>Choose your current curriculum and grade or level. If it changes later, contact Amaris to update it.</p>
          <form action={selectStudentCurriculum} className="grid gap-5">
            <StudentCurriculumFields />
            <button className="min-h-12 w-fit rounded-xl bg-[#0b2a5b] px-5 py-3 font-semibold text-white">Save learning profile</button>
          </form>
        </>}
    </section>
  </StudentDashboardShell>;
}
