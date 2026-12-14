import type { Metadata } from "next";
import { StudentDashboardShell } from "@/components/site/student-dashboard-shell";
import { ExamPreparationPanel } from "@/components/site/exam-preparation-panel";
import { requireVerifiedStudent } from "@/lib/auth";

export const dynamic = "force-dynamic";
export const metadata: Metadata = { title: "My Exam Preparations", robots: { index: false, follow: false } };

export default async function ExamPreparationsPage() {
  await requireVerifiedStudent("/dashboard/exam-preparations");
  return <StudentDashboardShell active="exam-preparations" title="My Exam Preparations"
    description="Revise one topic at a time using the original examination questions and matching memoranda.">
    <ExamPreparationPanel />
  </StudentDashboardShell>;
}
