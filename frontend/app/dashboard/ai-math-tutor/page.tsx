import type { Metadata } from "next";
import { StudentDashboardShell } from "@/components/site/student-dashboard-shell";
import { requireVerifiedStudent } from "@/lib/auth";
import { requestStudentMathTutor } from "@/lib/student-api";
import { MathTutorWorkspace } from "@/components/site/math-tutor-workspace";

export const dynamic = "force-dynamic";
export const metadata: Metadata = {
  title: "AI Mathematics Tutor",
  robots: { index: false, follow: false },
};

export default async function MathTutorPage() {
  await requireVerifiedStudent("/dashboard/ai-math-tutor");
  const access = await requestStudentMathTutor("access").catch(() => null);
  const payload = access?.ok ? await access.json().catch(() => null) : null;
  const eligibility = payload as { eligible?: boolean; narration?: boolean } | null;
  return (
    <StudentDashboardShell active="math-tutor" title="AI Mathematics Tutor" description="Bring a maths question. Work through it one step at a time.">
      {eligibility?.eligible === true
        ? <MathTutorWorkspace canNarrate={eligibility.narration === true} />
        : <section className="rounded-2xl border border-[#dce4ef] bg-white p-5 text-[#0b2347]">
            <h2 className="text-lg font-bold">{access?.status === 403 ? "Available to paid students" : "Tutor unavailable"}</h2>
            <p className="mt-2">{access?.status === 403 ? "A verified Amaris payment is required to open the tutor." : "Please try again later. No work has been uploaded."}</p>
          </section>}
    </StudentDashboardShell>
  );
}
