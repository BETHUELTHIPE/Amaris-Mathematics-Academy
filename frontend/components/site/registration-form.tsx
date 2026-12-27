import Link from "next/link";
import { registerAction } from "@/app/auth/actions";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { LocationFields } from "@/components/site/location-fields";
import { ParentDetailFields } from "@/components/site/parent-detail-fields";
import { SafeFormDraft } from "@/components/site/safe-form-draft";
import { SchoolField } from "@/components/site/school-field";
import { StudentCurriculumFields } from "@/components/site/student-curriculum-fields";
import { StudentDetailField as AuthField } from "@/components/site/student-detail-field";
import type { InitialLocation } from "@/lib/location-data";
import { teacherScopes } from "@/lib/student-curriculum";
import { mobileMessage, mobilePattern, teacherSchoolHint } from "@/lib/student-registration";

/** The registration form of a student, and of a school teacher who trains with us. */
export function RegistrationForm({ error, location, teacher = false }: { error?: string; location: InitialLocation; teacher?: boolean }) {
  const draftKey = teacher ? "teacher-registration-v1" : "student-registration-v1";
  return <>
    {error && <Alert variant="destructive" className="mt-6"><AlertDescription>{error}</AlertDescription></Alert>}
    <form action={registerAction} className="mt-7 grid gap-5">
      {teacher && <input type="hidden" name="accountType" value="teacher" />}
      <SafeFormDraft draftKey={draftKey} allowedFields={["firstName", "lastName", "email", "mobile", "institution"]} />
      <div className="grid gap-5 sm:grid-cols-2"><AuthField label="First name" name="firstName" minLength={2} maxLength={80} autoComplete="given-name" /><AuthField label="Last name" name="lastName" minLength={2} maxLength={80} autoComplete="family-name" /></div>
      <div className="grid gap-5 sm:grid-cols-2"><AuthField label="Email address" name="email" type="email" autoComplete="email" /><AuthField label="Cell number" name="mobile" type="tel" autoComplete="tel" maxLength={24} pattern={mobilePattern} title={mobileMessage} placeholder="071 234 5678" /></div>
      <LocationFields initial={location} draftKey={draftKey} returnTo={teacher ? "/teachers/register" : "/register"} />
      {teacher ? <fieldset>
        <legend className="mb-3 text-sm leading-6 text-[#52617a]">Choose the grade or level you want to start with. You can change it whenever you like.</legend>
        <StudentCurriculumFields allowedScopes={teacherScopes} />
      </fieldset> : <StudentCurriculumFields />}
      {teacher ? <SchoolField label="School, college or university where you teach" hint={teacherSchoolHint} /> : <SchoolField />}
      {!teacher && <ParentDetailFields />}
      <div className="grid gap-5 sm:grid-cols-2"><AuthField label="Password" name="password" type="password" autoComplete="new-password" /><AuthField label="Confirm password" name="confirmPassword" type="password" autoComplete="new-password" /></div>
      <p className="-mt-2 text-xs leading-5 text-[#60708a]">Use 12–72 characters with uppercase, lowercase, a number and a symbol.</p>
      <label className="flex items-start gap-3 rounded-xl bg-[#f5f7fb] p-4 text-sm leading-6 text-[#52617a]"><input name="terms" type="checkbox" required className="mt-1 size-4 accent-[#1f5bbd]" /><span>I accept the <Link href="/terms" className="font-semibold text-[#1f5bbd] underline">Terms</Link> and <Link href="/privacy" className="font-semibold text-[#1f5bbd] underline">Privacy Policy</Link>.</span></label>
      <button type="submit" className="min-h-12 rounded-full bg-[#0b2a5b] px-6 py-3 font-bold text-white transition hover:bg-[#123d79]">{teacher ? "Create teacher account" : "Create student profile"}</button>
    </form>
  </>;
}
