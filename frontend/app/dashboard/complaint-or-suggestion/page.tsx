import type { Metadata } from "next";
import { StudentDashboardShell } from "@/components/site/student-dashboard-shell";
import { StudentSupportChat } from "@/components/site/student-support-chat";
import { requireVerifiedStudent } from "@/lib/auth";

export const dynamic = "force-dynamic";
export const metadata: Metadata = {
  title: "Complaint or Suggestion Box",
  robots: { index: false, follow: false },
};

export default async function StudentSupportPage() {
  const student = await requireVerifiedStudent("/dashboard/complaint-or-suggestion");
  return (
    <StudentDashboardShell
      active="support"
      title="Complaint or Suggestion Box"
      description="Tell us about a problem with an Amaris service or share an idea for improving it."
    >
      <StudentSupportChat studentName={student.fullName} />
    </StudentDashboardShell>
  );
}
