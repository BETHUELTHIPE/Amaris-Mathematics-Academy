import Link from "next/link";
import { curriculumDisplay, type StudentCurriculum } from "@/lib/student-curriculum";

export function StudentCurriculumContext({ scope, teacher }: { scope: StudentCurriculum | null | undefined; teacher: boolean }) {
  return <section aria-label="Learning profile" className="mb-4 rounded-2xl border border-[#dce4ef] bg-white p-4 text-sm text-[#0b2347]">
    {scope === undefined ? <p role="alert">Your learning profile is temporarily unavailable. Please try again shortly.</p>
      : scope && teacher ? <div className="flex flex-wrap items-center justify-between gap-x-6 gap-y-1">
        <p>You are training in <strong>{curriculumDisplay(scope)}</strong>. Your AI Tutor, library and past papers follow this choice.</p>
        <Link className="inline-flex min-h-11 items-center font-semibold text-[#1f5bbd] underline" href="/dashboard/learning-profile" prefetch={false}>Change grade or level</Link>
      </div>
      : scope ? <p>Your learning profile: <strong>{curriculumDisplay(scope)}</strong>.</p>
      : <><p>Choose your curriculum and grade or level to open the materials for your class.</p>
        <Link className="mt-2 inline-flex min-h-11 items-center font-semibold text-[#1f5bbd] underline" href="/dashboard/learning-profile">Complete your learning profile</Link></>}
  </section>;
}
