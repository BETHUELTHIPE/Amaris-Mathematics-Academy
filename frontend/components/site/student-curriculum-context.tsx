import Link from "next/link";
import { changeTeacherCurriculum } from "@/app/dashboard/learning-profile/actions";
import type { Teaching } from "@/lib/student-api";
import { classKey, classScope, curriculumDisplay, type StudentCurriculum } from "@/lib/student-curriculum";

const link = "inline-flex min-h-11 items-center font-semibold text-[#1f5bbd] underline";

/** A teacher's classes. One tap moves the AI Tutor, library and past papers to another class. */
function TeacherClasses({ scope, teaching, page }: { scope: StudentCurriculum; teaching: Teaching; page: string }) {
  const active = classKey(scope);
  const classes = [...new Set([...teaching.grades, active])].map(classScope).filter(item => item !== null);
  return <div className="grid gap-3">
    <div className="flex flex-wrap items-start justify-between gap-x-6 gap-y-1">
      <div className="min-w-0 [overflow-wrap:anywhere]">
        <h2 className="text-base font-semibold">Your classes</h2>
        <p className="mt-1 text-[#455775]">{[teaching.subjects.join(", "), teaching.school].filter(Boolean).join(" at ")}</p>
      </div>
      <Link className={link} href="/dashboard/learning-profile" prefetch={false}>{teaching.grades.length ? "Change what you teach" : "Add the grades and subjects you teach"}</Link>
    </div>
    <form action={changeTeacherCurriculum} aria-label="Class you are preparing for" className="flex flex-wrap gap-2">
      <input type="hidden" name="next" value={page} />
      {classes.map(item => {
        const key = classKey(item);
        return <button key={key} name="class" value={key} aria-pressed={key === active} className={`min-h-11 rounded-full border px-4 font-semibold ${key === active
          ? "border-[#0b2a5b] bg-[#0b2a5b] text-white" : "border-[#c9d5e5] bg-white text-[#263852] hover:border-[#1f5bbd] hover:bg-[#edf4ff]"}`}>{curriculumDisplay(item)}</button>;
      })}
    </form>
    <p>You are preparing for <strong>{curriculumDisplay(scope)}</strong>. Your AI Tutor, library and past papers follow this choice.</p>
  </div>;
}

export function StudentCurriculumContext({ scope, teaching, page }: { scope: StudentCurriculum | null | undefined; teaching: Teaching | null; page: string }) {
  return <section aria-label="Learning profile" className="mb-4 rounded-2xl border border-[#dce4ef] bg-white p-4 text-sm text-[#0b2347]">
    {scope === undefined ? <p role="alert">Your learning profile is temporarily unavailable. Please try again shortly.</p>
      : scope && teaching ? <TeacherClasses scope={scope} teaching={teaching} page={page} />
      : scope ? <p>Your learning profile: <strong>{curriculumDisplay(scope)}</strong>.</p>
      : <><p>Choose your curriculum and grade or level to open the materials for your class.</p>
        <Link className={`mt-2 ${link}`} href="/dashboard/learning-profile">Complete your learning profile</Link></>}
  </section>;
}
