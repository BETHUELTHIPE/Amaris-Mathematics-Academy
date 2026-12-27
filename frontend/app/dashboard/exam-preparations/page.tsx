import type { Metadata } from "next";
import { StudentDashboardShell } from "@/components/site/student-dashboard-shell";
import { ExamPreparationPanel } from "@/components/site/exam-preparation-panel";
import { StudentCurriculumContext } from "@/components/site/student-curriculum-context";
import { getStudentCurriculum, getTeaching } from "@/lib/student-api";
import { schoolScope } from "@/lib/student-curriculum";
import { requireVerifiedStudent } from "@/lib/auth";

export const dynamic = "force-dynamic";
export const metadata: Metadata = { title: "My Exam Preparations", robots: { index: false, follow: false } };

export default async function ExamPreparationsPage() {
  await requireVerifiedStudent("/dashboard/exam-preparations");
  const [scope, teaching] = await Promise.all([getStudentCurriculum().catch(() => undefined), getTeaching()]);
  const school = schoolScope(scope);
  return <StudentDashboardShell active="exam-preparations" title="My Exam Preparations"
    description="Revise one topic at a time using the original examination questions and matching memoranda.">
    <StudentCurriculumContext scope={scope} teaching={teaching} page="/dashboard/exam-preparations" />
    {school ? <ExamPreparationPanel school={school} />
      : scope && <p className="rounded-2xl border border-[#dce4ef] bg-white p-4 text-[#0b2347]">Exam preparations cover school grades 8 to 12 and NC(V) levels 2 to 4.</p>}
  </StudentDashboardShell>;
}
