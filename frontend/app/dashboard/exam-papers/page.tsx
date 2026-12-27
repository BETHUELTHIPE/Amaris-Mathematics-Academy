import type { Metadata } from "next";
import { getStudentCurriculum, isSchoolTeacher } from "@/lib/student-api";
import { StudentCurriculumContext } from "@/components/site/student-curriculum-context";
import { OfficialLibrarySources } from "@/components/library/official-library-sources";
import { StudentDashboardShell } from "@/components/site/student-dashboard-shell";
import { requireVerifiedStudent } from "@/lib/auth";

export const dynamic = "force-dynamic";
export const metadata: Metadata = {
  title: "Past Papers & Memos | Student Dashboard",
  robots: { index: false, follow: false },
};

export default async function StudentExamPapersPage() {
  await requireVerifiedStudent("/dashboard/exam-papers");
  const [scope, teacher] = await Promise.all([getStudentCurriculum().catch(() => undefined), isSchoolTeacher()]);
  return (
    <StudentDashboardShell
      active="exam-papers"
      title="Past papers & memos"
      description="Open question papers and marking guidelines for your saved curriculum and level."
    >
      <StudentCurriculumContext scope={scope} teacher={teacher} />
      {scope && <OfficialLibrarySources scope={scope} examOnly />}
    </StudentDashboardShell>
  );
}
