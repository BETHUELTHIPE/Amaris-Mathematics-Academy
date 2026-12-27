import type { Metadata } from "next";
import { StudentDashboardShell } from "@/components/site/student-dashboard-shell";
import { requireVerifiedStudent } from "@/lib/auth";
import { getStudentCurriculum, getTeaching, requestStudentMathTutor, requestStudentMathVault } from "@/lib/student-api";
import { schoolScope } from "@/lib/student-curriculum";
import { MathPresenceControl } from "@/components/site/math-presence-control";
import { MathTopicLessonPanel } from "@/components/site/math-topic-lesson-panel";
import { StudentCurriculumContext } from "@/components/site/student-curriculum-context";
import { MathTutorWorkspace } from "@/components/site/math-tutor-workspace";

import { GuardianContactPanel } from "@/components/site/guardian-contact-panel";

import type { VaultItem } from "@/lib/math-tutor-vault";

export const dynamic = "force-dynamic";
export const metadata: Metadata = {
  title: "AI Mathematics Tutor",
  robots: { index: false, follow: false },
};

export default async function MathTutorPage() {
  const student = await requireVerifiedStudent("/dashboard/ai-math-tutor");
  const [access, scope, teaching] = await Promise.all([
    requestStudentMathTutor("access").catch(() => null), getStudentCurriculum().catch(() => undefined), getTeaching(),
  ]);
  const school = schoolScope(scope);
  const payload = access?.ok ? await access.json().catch(() => null) : null;
  const eligibility = payload as { eligible?: boolean; topic_lessons?: boolean; activities?: boolean; narration?: boolean; presence?: boolean; videos_limit?: number; videos_remaining?: number; videos_reset_at?: string } | null;
  const archive = eligibility?.eligible ? await requestStudentMathVault("", "GET").catch(() => null) : null;
  const library = (archive?.ok ? await archive.json().catch(() => null) : null) as { items?: VaultItem[]; next_offset?: number | null } | null;
  return (
    <StudentDashboardShell active="math-tutor" title="AI Mathematics Tutor" description="Bring a maths question. Work through it one step at a time.">
      <StudentCurriculumContext scope={scope} teaching={teaching} page="/dashboard/ai-math-tutor" />
      {eligibility?.eligible === true && school
        ? <>
          {eligibility.presence === true && <MathPresenceControl workspaceId="math-workspace-interactions" />}
          <div id="math-workspace-interactions">
            {eligibility.topic_lessons === true && <MathTopicLessonPanel school={school} />}
            <MathTutorWorkspace school={school} canPractise={eligibility.activities === true} canNarrate={eligibility.narration === true}
              initialQuota={{ limit: eligibility.videos_limit ?? 5, remaining: eligibility.videos_remaining ?? 0, resetAt: eligibility.videos_reset_at ?? null }} saved={Array.isArray(library?.items) ? library.items : []} initialOffset={library?.next_offset ?? null}
              owner={{ name: student.fullName || student.firstName, email: student.email, mobile: student.mobile }} />
          </div>
          {!teaching && <GuardianContactPanel />}
        </>
        : scope !== undefined && !school
        ? scope && <p className="rounded-2xl border border-[#dce4ef] bg-white p-5 text-[#0b2347]">The AI tutor covers school grades 8 to 12 and NC(V) levels 2 to 4.</p>
        : <section className="rounded-2xl border border-[#dce4ef] bg-white p-5 text-[#0b2347]">
            <h2 className="text-lg font-bold">{access?.status === 403 ? teaching ? "Opens after your first payment" : "Available to paid students" : "Tutor unavailable"}</h2>
            <p className="mt-2">{access?.status === 403 ? teaching ? "Pay for a video, a live session or a course, and the AI Tutor opens here." : "A verified Amaris payment is required to open the tutor." : "Please try again later. No work has been uploaded."}</p>
          </section>}
    </StudentDashboardShell>
  );
}
