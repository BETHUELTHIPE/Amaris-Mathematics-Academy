import catalogue from "@/lib/exam-papers.json";
import type { StudentCurriculum } from "@/lib/student-curriculum";

export type ExamPaper = { subject: string; language: string; paper: number; question: string | null; memo: string | null; insert: string | null };
export type ExamSession = { curriculum: string; level: string; year: number; sitting: string; note: string; url: string; papers: ExamPaper[] };
export type ExamArchive = { curriculum: string; level: string; title: string; authority: string; url: string };

/** Official links for exactly the student's saved curriculum and level. */
export function examPapersFor(scope: StudentCurriculum): { sessions: ExamSession[]; archives: ExamArchive[] } {
  const matches = (row: { curriculum: string; level: string }) => row.curriculum === scope.curriculum && row.level === scope.academic_level;
  return { sessions: (catalogue.sessions as ExamSession[]).filter(matches), archives: catalogue.archives.filter(matches) };
}
