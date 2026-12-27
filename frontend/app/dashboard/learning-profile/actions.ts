"use server";

import { redirect } from "next/navigation";
import { requireVerifiedStudent, safeRelativePath } from "@/lib/auth";
import { answerNewYear, answerSchool, getStudentCurriculum, saveStudentCurriculum, saveStudentSchool, saveTeaching } from "@/lib/student-api";
import { registrationDetails, schoolCode, teachingFromForm } from "@/lib/student-registration";
import { classScope, offeredCurriculum } from "@/lib/student-curriculum";

const path = "/dashboard/learning-profile";
function reject(message: string): never {
  redirect(`${path}?error=${encodeURIComponent(message)}`);
}

export async function selectStudentCurriculum(form: FormData): Promise<never> {
  await requireVerifiedStudent(path);
  const scope = offeredCurriculum(form.get("curriculum"), form.get("academicLevel"));
  if (!scope) reject("Choose a curriculum and one of its available grades or levels.");
  const existing = await getStudentCurriculum().catch(() => undefined);
  if (existing === undefined) reject("Your profile is temporarily unavailable. Please try again.");
  if (existing) redirect(path);

  let saved = false;
  try {
    await saveStudentCurriculum(scope);
    saved = true;
  } catch {
    // The request may have succeeded before the connection closed. A reload
    // displays the saved assignment and does not retry the write automatically.
  }
  if (!saved) reject("We could not confirm the change. Check the saved profile before retrying.");
  redirect("/dashboard");
}

/** A teacher works in one grade at a time and changes it freely. The student API refuses this for a student. */
export async function changeTeacherCurriculum(form: FormData): Promise<never> {
  await requireVerifiedStudent(path);
  const scope = classScope(form.get("class"));
  if (!scope) reject("Choose one of your classes.");
  const saved = await saveStudentCurriculum(scope).then(() => true, () => false);
  if (!saved) reject("Your grade or level could not be changed. Please try again.");
  redirect(safeRelativePath(String(form.get("next") ?? "")));
}

/** The grades and subjects a teacher teaches, which are the classes on their dashboard. */
export async function changeTeaching(form: FormData): Promise<never> {
  await requireVerifiedStudent(path);
  const teaching = teachingFromForm(form);
  if ("error" in teaching) reject(teaching.error);
  const saved = await saveTeaching(teaching.grades, teaching.subjects).then(() => true, () => false);
  if (!saved) reject("Your grades and subjects could not be saved. Please try again.");
  redirect(`${path}?teaching=saved`);
}

/** The grade for the new school year. The student API accepts only this grade or the next one, once a year. */
export async function chooseNewYearGrade(form: FormData): Promise<never> {
  await requireVerifiedStudent(path);
  const saved = await answerNewYear(String(form.get("academicLevel") ?? "")).then(() => true, () => false);
  if (!saved) reject("We could not confirm your new grade. Check it below before you try again.");
  redirect("/dashboard");
}

export async function changeSchool(form: FormData): Promise<never> {
  await requireVerifiedStudent(path);
  const name = registrationDetails.institution.safeParse(form.get("institution"));
  if (!name.success) reject(name.error.issues[0].message);
  const saved = await saveStudentSchool(name.data, schoolCode(form.get("schoolCode"))).then(() => true, () => false);
  if (!saved) reject("Your school could not be saved. Please try again.");
  redirect(`${path}?school=saved`);
}

/** The student decides whether a school sees their progress. Only their own answer changes it. */
export async function answerSchoolSharing(form: FormData): Promise<never> {
  await requireVerifiedStudent(path);
  const id = Number(form.get("school"));
  if (!Number.isSafeInteger(id) || id <= 0) reject("Choose a school.");
  const saved = await answerSchool({ id, agrees: form.get("answer") === "agree" }).then(() => true, () => false);
  if (!saved) reject("Your answer could not be saved. Please try again.");
  redirect(`${path}#schools`);
}
