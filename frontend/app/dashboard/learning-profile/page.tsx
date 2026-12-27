import type { Metadata } from "next";
import Link from "next/link";
import { StudentCurriculumFields } from "@/components/site/student-curriculum-fields";
import { StudentDashboardShell } from "@/components/site/student-dashboard-shell";
import { requireVerifiedStudent } from "@/lib/auth";
import { NewYearGrade } from "@/components/site/new-year-grade";
import { SchoolField } from "@/components/site/school-field";
import { SchoolSharingPanel } from "@/components/site/school-sharing";
import { TeachingFields } from "@/components/site/teaching-fields";
import { getNewYear, getSchoolSharing, getStudentCurriculum, getStudentSchool, getTeaching } from "@/lib/student-api";
import { curriculumDisplay } from "@/lib/student-curriculum";
import { teacherSchoolHint } from "@/lib/student-registration";
import { changeSchool, changeTeaching, selectStudentCurriculum } from "./actions";

export const dynamic = "force-dynamic";
export const metadata: Metadata = { title: "Learning profile", robots: { index: false, follow: false } };

export default async function LearningProfile({ searchParams }: { searchParams: Promise<{ error?: string; school?: string; teaching?: string }> }) {
  await requireVerifiedStudent("/dashboard/learning-profile");
  const [scope, newYear, school, sharing, teaching, { error, school: schoolSaved, teaching: teachingSaved }] = await Promise.all([
    getStudentCurriculum().catch(() => undefined), getNewYear().catch(() => null),
    getStudentSchool().catch(() => null), getSchoolSharing().catch(() => []), getTeaching(), searchParams,
  ]);

  return <StudentDashboardShell active="profile" title="Learning profile" description="Your saved curriculum and level determine the learning materials you can access.">
    {error && scope !== null && <p role="alert" className="mb-4 rounded-2xl border border-red-200 bg-red-50 p-4 text-[#9b2525]">{error}</p>}
    <NewYearGrade newYear={newYear} />
    <section className="grid gap-4 rounded-2xl border border-[#dce4ef] bg-white p-5">
      {scope === undefined ? <p role="alert">Your learning profile is temporarily unavailable. Refresh this page to check again.</p>
        : scope && teaching ? <>
          <div>
            <h2 className="text-lg font-semibold text-[#0b2347]">What you teach</h2>
            <p className="mt-1">These are the classes on your dashboard. Change them whenever you like. Everything you paid for stays open.</p>
            {teachingSaved === "saved" && <p role="status" className="mt-2 font-semibold text-[#13715f]">Your grades and subjects are saved.</p>}
          </div>
          <form action={changeTeaching} className="grid gap-5">
            <TeachingFields grades={teaching.grades} subjects={teaching.subjects} />
            <button className="min-h-12 w-fit rounded-xl bg-[#0b2a5b] px-5 py-3 font-semibold text-white">Save grades and subjects</button>
          </form>
        </> : scope ? <>
          <p className="text-lg font-semibold text-[#0b2347]">{curriculumDisplay(scope)}</p>
          <p>Each January we ask if you moved up a grade. Contact Amaris if your grade or curriculum is wrong.</p>
          <Link className="w-fit font-semibold text-[#1f5bbd] underline" href="/contact">Contact support</Link>
        </> : <>
          {error && <p role="alert" className="text-[#9b2525]">{error}</p>}
          <p>Choose your current curriculum and grade or level. Each January we ask if you moved up a grade.</p>
          <form action={selectStudentCurriculum} className="grid gap-5">
            <StudentCurriculumFields />
            <button className="min-h-12 w-fit rounded-xl bg-[#0b2a5b] px-5 py-3 font-semibold text-white">Save learning profile</button>
          </form>
        </>}
    </section>
    {school && <section aria-labelledby="your-school" className="mt-4 grid gap-4 rounded-2xl border border-[#dce4ef] bg-white p-5">
      <div>
        <h2 id="your-school" className="text-lg font-semibold text-[#0b2347]">Your school or college</h2>
        <p className="mt-1">{school.name || "Not given yet"}{school.place && `, ${school.place}`}</p>
        {schoolSaved === "saved" && <p role="status" className="mt-2 font-semibold text-[#13715f]">Your school is saved.</p>}
      </div>
      <form action={changeSchool} className="grid gap-5">
        <SchoolField label={school.code ? "Did you change schools?" : "Find your school on the list"} hint={teaching ? teacherSchoolHint : undefined} />
        <button className="min-h-12 w-fit rounded-xl bg-[#0b2a5b] px-5 py-3 font-semibold text-white">Save school</button>
      </form>
    </section>}
    <SchoolSharingPanel schools={sharing} />
  </StudentDashboardShell>;
}
