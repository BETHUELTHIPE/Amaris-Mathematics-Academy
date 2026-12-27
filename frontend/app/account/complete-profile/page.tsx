import type { Metadata } from "next";
import Link from "next/link";
import { completeStudentProfile } from "./actions";
import { Footer } from "@/components/site/footer";
import { Header } from "@/components/site/header";
import { LocationFields } from "@/components/site/location-fields";
import { ParentDetailFields } from "@/components/site/parent-detail-fields";
import { SchoolField } from "@/components/site/school-field";
import { SafeFormDraft } from "@/components/site/safe-form-draft";
import { StudentCurriculumFields } from "@/components/site/student-curriculum-fields";
import { StudentDetailField } from "@/components/site/student-detail-field";
import { requireVerifiedAccount, safeRelativePath } from "@/lib/auth";
import type { LocationValues } from "@/lib/location-data";
import { initialLocation } from "@/lib/location-server";
import { getVerifiedStudentBookingName } from "@/lib/registered-booking-name";
import { getStudentCurriculum } from "@/lib/student-api";
import { teacherScopes } from "@/lib/student-curriculum";
import { mobileMessage, mobilePattern, teacherSchoolHint } from "@/lib/student-registration";

export const dynamic = "force-dynamic";
export const metadata: Metadata = {
  title: "Your details",
  robots: { index: false, follow: false },
};

const draftKey = "student-details-v1";

export default async function CompleteProfilePage({
  searchParams,
}: {
  searchParams: Promise<{ error?: string; next?: string; as?: string } & Partial<LocationValues>>;
}) {
  const student = await requireVerifiedAccount("/account/complete-profile");
  const params = await searchParams;
  const { error } = params;
  const next = safeRelativePath(params.next);
  const missing = new Set(student.missingDetails);
  const [currentName, location, savedCurriculum] = await Promise.all([
    getVerifiedStudentBookingName(student.id),
    missing.has("location") ? initialLocation(params) : null,
    missing.has("curriculum") ? getStudentCurriculum().catch(() => null) : null,
  ]);
  const completing = missing.size > 0;
  // Someone who already gave a grade is registered as a learner, and only staff can change that.
  const mayBeTeacher = missing.has("curriculum") && !savedCurriculum;
  const teacher = mayBeTeacher && params.as === "teacher";

  return (
    <main className="min-h-screen bg-[#f5f7fb]">
      <Header />
      <section className="mx-auto max-w-2xl px-5 py-16">
        <div className="rounded-3xl border border-[#dce4ef] bg-white p-7 shadow-sm sm:p-10">
          <p className="eyebrow">{!completing ? "Your account" : teacher ? "Teacher registration" : "Student registration"}</p>
          <h1 className="mt-4 text-3xl font-semibold text-[#07152d]">{completing ? "Complete your registration" : "Change your name"}</h1>
          <p className="mt-4 text-sm leading-7 text-[#526781]">
            {completing
              ? "We need a few more details before you continue. All fields below are required."
              : "Use your actual first and last name. It appears on your bookings and invoices."}
          </p>
          <p className="mt-4 rounded-xl bg-[#f1f5fb] p-4 text-sm text-[#263852] [overflow-wrap:anywhere]">
            Verified email: <strong>{student.email}</strong>
          </p>
          {error && <p role="alert" className="mt-5 rounded-xl border border-red-200 bg-red-50 p-4 text-sm text-red-900">{error}</p>}
          <form action={completeStudentProfile} className="mt-7 grid gap-5">
            <input type="hidden" name="next" value={next} />
            {teacher && <input type="hidden" name="accountType" value="teacher" />}
            <SafeFormDraft draftKey={draftKey} allowedFields={["mobile", "institution"]} />
            <div className="grid gap-5 sm:grid-cols-2">
              <StudentDetailField label="First name" name="firstName" autoComplete="given-name" minLength={2} maxLength={80} defaultValue={currentName?.firstName || ""} />
              <StudentDetailField label="Last name" name="lastName" autoComplete="family-name" minLength={2} maxLength={80} defaultValue={currentName?.lastName || ""} />
            </div>
            {missing.has("mobile") && <StudentDetailField label="Cell number" name="mobile" type="tel" autoComplete="tel" maxLength={24} pattern={mobilePattern} title={mobileMessage} placeholder="071 234 5678" />}
            {location && <LocationFields initial={location} draftKey={draftKey} returnTo="/account/complete-profile" />}
            {mayBeTeacher && (teacher ? <StudentCurriculumFields allowedScopes={teacherScopes} /> : <StudentCurriculumFields />)}
            {missing.has("institution") && (teacher ? <SchoolField label="School, college or university where you teach" hint={teacherSchoolHint} /> : <SchoolField />)}
            {missing.has("parent") && !teacher && <ParentDetailFields />}
            {missing.has("terms") && <label className="flex items-start gap-3 rounded-xl bg-[#f5f7fb] p-4 text-sm leading-6 text-[#52617a]">
              <input name="terms" type="checkbox" required className="mt-1 size-4 accent-[#1f5bbd]" />
              <span>I accept the <Link href="/terms" className="font-semibold text-[#1f5bbd] underline">Terms</Link> and <Link href="/privacy" className="font-semibold text-[#1f5bbd] underline">Privacy Policy</Link>.</span>
            </label>}
            <button type="submit" className="min-h-12 rounded-full bg-[#0b2a5b] px-6 py-3 font-bold text-white transition hover:bg-[#123d79]">
              {completing ? "Save and continue" : "Save name"}
            </button>
          </form>
          <p className="mt-6 text-sm text-[#526781]">
            {mayBeTeacher && (teacher
              ? <>Are you a learner? <Link href={`/account/complete-profile?next=${encodeURIComponent(next)}`} className="font-semibold text-[#1f5bbd]">Register as a student</Link>.<br /></>
              : <>Do you teach at a school or college? <Link href={`/account/complete-profile?as=teacher&next=${encodeURIComponent(next)}`} className="font-semibold text-[#1f5bbd]">Register for teacher training</Link>.<br /></>)}
            {completing
              ? <>Are you an Amaris tutor? <Link href="/tutor/dashboard" className="font-semibold text-[#1f5bbd]">Go to the tutor pages</Link>.</>
              : <Link href={next} className="font-semibold text-[#1f5bbd]">Go back</Link>}
          </p>
        </div>
      </section>
      <Footer />
    </main>
  );
}
