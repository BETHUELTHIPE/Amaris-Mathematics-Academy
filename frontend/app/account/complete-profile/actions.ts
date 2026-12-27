"use server";

import { redirect } from "next/navigation";
import { z } from "zod";
import { requireVerifiedAccount, safeRelativePath } from "@/lib/auth";
import { parseLocation } from "@/lib/location-server";
import { getStudentCurriculum, saveStudentCurriculum } from "@/lib/student-api";
import { offeredCurriculum, studentCurriculum } from "@/lib/student-curriculum";
import { missingRegistrationDetails, parentDetailsFromForm, registeredBookingName, registrationDetails, schoolCode, teacherParentDetails, teachingFromForm } from "@/lib/student-registration";
import { createSupabaseServerClient } from "@/lib/supabase/server";

const actualName = (value: z.ZodString) => value
  .regex(/^[\p{L}\p{M}][\p{L}\p{M}\s'’-]*$/u, "Use your actual first or last name (letters only).");
const nameSchema = z.object({
  firstName: actualName(registrationDetails.firstName),
  lastName: actualName(registrationDetails.lastName),
});

/**
 * A verified student completes their OWN Supabase account: their name, and
 * only the registration details the account does not have yet.
 * Never accept a user ID, email, payment name, or role from a form.
 * Django reads the same account, so it registers a new student, or fills the
 * gaps in an existing record, on the next request.
 */
export async function completeStudentProfile(form: FormData): Promise<never> {
  const next = safeRelativePath(String(form.get("next") ?? ""));
  const asTeacher = form.get("accountType") === "teacher";
  const rejected = (message: string): never => redirect(
    `/account/complete-profile?${asTeacher ? "as=teacher&" : ""}next=${encodeURIComponent(next)}&error=${encodeURIComponent(message)}`);

  const identity = await requireVerifiedAccount("/account/complete-profile");
  const missing = new Set(identity.missingDetails);
  const savedCurriculum = missing.has("curriculum") ? await getStudentCurriculum().catch(() => null) : null;
  // Someone who already gave a grade is registered as a learner, and only staff can change that.
  const teacher = asTeacher && missing.has("curriculum") && !savedCurriculum;
  const parsed = nameSchema.safeParse({ firstName: form.get("firstName"), lastName: form.get("lastName") });
  if (!parsed.success) return rejected(parsed.error.issues[0].message);
  const { firstName, lastName } = parsed.data;
  const details: Record<string, string | boolean | string[]> = { first_name: firstName, last_name: lastName };
  if (!registeredBookingName(details)) return rejected("Enter your actual name. A generic name cannot be used.");

  for (const field of ["mobile", "institution"] as const) {
    if (!missing.has(field)) continue;
    const answer = registrationDetails[field].safeParse(form.get(field));
    if (!answer.success) return rejected(answer.error.issues[0].message);
    details[field] = answer.data;
  }
  if (missing.has("institution")) details.school_code = schoolCode(form.get("schoolCode"));
  if (missing.has("location")) {
    const location = await parseLocation(Object.fromEntries(form));
    if (!location.value) return rejected(Object.values(location.errors)[0] || "Please choose your location.");
    Object.assign(details, location.value);
  }
  if (missing.has("curriculum")) {
    // A grade the academy already saved is kept. Only staff can change it.
    const teaching = teacher ? teachingFromForm(form) : null;
    if (teaching && "error" in teaching) return rejected(teaching.error);
    // A teacher starts in the first class they ticked.
    const scope = savedCurriculum ?? teaching?.first ?? offeredCurriculum(form.get("curriculum"), form.get("academicLevel"));
    if (!scope) return rejected("Choose a curriculum and a grade or level that belongs to it.");
    Object.assign(details, scope);
    if (teaching) Object.assign(details, { teaching_grades: teaching.grades, teaching_subjects: teaching.subjects });
  }
  if (teacher) details.account_type = "teacher";
  if (missing.has("parent")) {
    const parent = teacher ? { value: teacherParentDetails } : parentDetailsFromForm(form, identity.email);
    if ("error" in parent) return rejected(parent.error);
    Object.assign(details, parent.value);
  }
  if (missing.has("terms")) {
    if (form.get("terms") !== "on") return rejected("Accept the Terms and Privacy Policy to continue.");
    details.terms_accepted_at = new Date().toISOString();
  }

  let saved = false;
  try {
    const supabase = await createSupabaseServerClient();
    const { data: original, error: readError } = await supabase.auth.getUser();
    if (!readError && original.user?.id === identity.id && original.user.email_confirmed_at) {
      const { error: updateError } = await supabase.auth.updateUser({ data: details });
      if (!updateError) {
        const { data: verified, error: verifyError } = await supabase.auth.getUser();
        const metadata = verified.user?.user_metadata;
        const name = registeredBookingName(metadata);
        saved = !verifyError && verified.user?.id === identity.id && Boolean(verified.user.email_confirmed_at) &&
          name?.firstName === firstName && name.lastName === lastName &&
          missingRegistrationDetails(metadata, identity.email).length === 0;
      }
    }
  } catch {
    saved = false;
  }
  if (!saved) return rejected("Your details could not be saved. Please try again or contact Amaris support.");

  if (missing.has("curriculum")) {
    // Registers a new student now, so their number is ready on the next page.
    // If this fails, the next page does the same from the saved account.
    const scope = studentCurriculum(details.curriculum, details.academic_level);
    if (scope) await saveStudentCurriculum(scope).catch(() => undefined);
  }
  redirect(next);
}
