import type { Metadata } from "next";
import Link from "next/link";
import { CircleCheck, LockKeyhole } from "lucide-react";
import { ParentReportsPanel } from "@/components/site/parent-reports-panel";
import { StudentContactDetails } from "@/components/site/student-contact-details";
import { StudentDashboardShell } from "@/components/site/student-dashboard-shell";
import { requireVerifiedStudent } from "@/lib/auth";
import { getStudentNumber, getStudentParent, isSchoolTeacher } from "@/lib/student-api";

export const dynamic = "force-dynamic";
export const metadata: Metadata = { title: "Profile & Security — Student Dashboard", robots: { index: false, follow: false } };

export default async function StudentAccountPage({ searchParams }: { searchParams: Promise<{ parent?: string; parentError?: string }> }) {
  const student = await requireVerifiedStudent("/dashboard/account");
  const [number, parent, teacher, params] = await Promise.all([
    getStudentNumber().catch(() => null), getStudentParent().catch(() => null), isSchoolTeacher(), searchParams,
  ]);
  return <StudentDashboardShell active="profile" title="Profile & security" description="Check your contact details and manage how you sign in.">
    <div className="grid min-w-0 gap-4 xl:grid-cols-2">
      <section className="min-w-0 rounded-2xl border border-[#dce4ef] bg-white p-5 sm:p-7" aria-labelledby="account-personal">
        <h2 id="account-personal" className="text-xl font-semibold text-[#0b2a5b]">Your details</h2>
        <StudentContactDetails student={student} number={number} teacher={teacher} />
        <Link href="/account/complete-profile?next=/dashboard/account" prefetch={false} className="mt-3 inline-flex min-h-11 items-center text-sm font-semibold text-[#1f5bbd] underline underline-offset-4 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[#1f5bbd]">{student.fullName ? "Change your name" : "Add your name"}</Link>
        <p className="mt-3 flex w-fit items-center gap-2 rounded-full bg-[#ecf7f2] px-3 py-2 text-sm font-semibold text-[#166752]"><CircleCheck className="size-4" aria-hidden="true" />Email verified</p>
      </section>
      <section className="min-w-0 rounded-2xl border border-[#dce4ef] bg-white p-5 sm:p-7" aria-labelledby="account-password">
        <h2 id="account-password" className="flex items-center gap-2 text-xl font-semibold text-[#0b2a5b]"><LockKeyhole className="size-5 shrink-0" aria-hidden="true" />Password</h2>
        <p className="mt-4 max-w-prose text-sm leading-6 text-[#455775]">Request a secure link to change your password. Amaris will only send a link after you submit the request.</p>
        <Link href="/forgot-password" prefetch={false} className="mt-5 inline-flex min-h-12 w-full items-center justify-center rounded-xl bg-[#0b2a5b] px-4 py-3 text-center text-sm font-semibold text-white hover:bg-[#123d79] focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[#1f5bbd] sm:w-auto">Request a password reset</Link>
      </section>
      {!teacher && <ParentReportsPanel parent={parent} saved={params.parent === "saved"} error={params.parentError} />}
    </div>
  </StudentDashboardShell>;
}
