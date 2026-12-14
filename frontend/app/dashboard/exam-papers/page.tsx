import type { Metadata } from "next";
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
  return (
    <StudentDashboardShell
      active="exam-papers"
      title="Past papers & memos"
      description="Choose an official exam archive, then open a question paper and its marking guidelines."
    >
      <OfficialLibrarySources examOnly />
    </StudentDashboardShell>
  );
}
