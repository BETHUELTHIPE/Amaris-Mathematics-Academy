import Link from "next/link";
import { ExamPaperBrowser } from "@/components/library/exam-paper-browser";
import { examPapersFor } from "@/lib/exam-papers";
import { curriculumDisplay, type StudentCurriculum } from "@/lib/student-curriculum";

const linkStyle = "inline-flex min-h-11 items-center py-2 font-semibold text-[#1f5bbd] underline-offset-4 hover:underline";

export function OfficialLibrarySources({ scope, examOnly = false }: { scope: StudentCurriculum; examOnly?: boolean }) {
  const { sessions, archives } = examPapersFor(scope);
  const hasPapers = sessions.length + archives.length > 0;
  if (examOnly) return hasPapers ? <ExamPaperBrowser sessions={sessions} archives={archives} /> : <p className="rounded-2xl border border-[#dce4ef] bg-white p-5 text-sm text-[#465e7d]">No official exam papers or memos are published for {curriculumDisplay(scope)} yet.</p>;
  const grade = scope.curriculum === "caps" ? scope.academic_level.replace("Grade ", "") : null;
  if (!grade && !hasPapers) return <p className="rounded-2xl border border-[#dce4ef] bg-white p-5 text-sm text-[#465e7d]">No verified external learning resources are linked for {curriculumDisplay(scope)} yet.</p>;
  return <div className="mt-8 space-y-6">
    {grade && <section aria-labelledby="official-library-heading" className="space-y-4">
      <div>
        <h2 id="official-library-heading" className="text-xl font-semibold text-[#0b2a5b]">Official learning resources</h2>
        <p className="mt-1 text-sm text-[#60708a]">This link opens the publisher’s website in a new tab.</p>
      </div>
      <article className="rounded-2xl border border-[#dce4ef] bg-white p-5">
        <p className="text-xs font-semibold text-[#60708a]">Siyavula</p>
        <h3 className="mt-2 font-semibold text-[#0b2a5b]">CAPS Grade {grade} Mathematics</h3>
        <a href={`https://www.siyavula.com/read/za/mathematics/grade-${grade}`} target="_blank" rel="noreferrer" className={linkStyle}>Open Grade {grade} textbook<span className="sr-only"> (opens in a new tab)</span></a>
      </article>
    </section>}
    {hasPapers && <Link href="/dashboard/exam-papers" className={linkStyle}>See past papers and memos for {curriculumDisplay(scope)}</Link>}
  </div>;
}
