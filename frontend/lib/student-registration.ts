import { z } from "zod";
import { classKey, classScope, studentCurriculum, teacherScopes, type ClassKey, type StudentCurriculum } from "./student-curriculum";

/**
 * Every detail a student must give before they are registered. The form, the
 * page a Google student completes, and the private pages all use these rules.
 * The student API checks the same rules in backend/content/authentication.py.
 */

/** 7 to 15 digits, with an optional + and spaces, brackets or dashes between them. */
export const mobilePattern = "\\+?(?:[ \\(\\)\\-]*[0-9]){7,15}[ \\(\\)\\-]*";
export const mobileMessage = "Enter a valid cell number, for example 071 234 5678.";
export const institutionHint = "Type part of the name and choose your school. Not on the list? Write its full name. Not at a school? Write “Private learner”.";
export const teacherSchoolHint = "Type part of the name and choose it. Not on the list? Write its full name.";

/** The code of a school picked from the list, or empty when the name was typed. The student API checks it again. */
export function schoolCode(value: unknown): string {
  return typeof value === "string" && /^[a-z0-9-]{1,40}$/.test(value) ? value : "";
}
const mobileRule = new RegExp(`^${mobilePattern}$`);

const text = (message: string, maximum: number, tooLong: string) =>
  z.string({ message }).trim().min(2, message).max(maximum, tooLong);

export const registrationDetails = {
  firstName: text("Enter your first name.", 80, "Your first name must be 80 characters or fewer."),
  lastName: text("Enter your last name.", 80, "Your last name must be 80 characters or fewer."),
  mobile: z.string({ message: mobileMessage }).trim().max(24, mobileMessage).regex(mobileRule, mobileMessage),
  institution: text("Enter your school, college or university.", 120, "Your school name must be 120 characters or fewer."),
};

export type RegistrationDetail = "name" | "mobile" | "location" | "curriculum" | "institution" | "parent" | "terms";
type Metadata = Record<string, unknown> | null | undefined;

const parentName = text("Enter your parent’s or guardian’s full name.", 120, "Your parent’s name must be 120 characters or fewer.");
const parentEmail = z.string({ message: "Enter your parent’s or guardian’s email address." })
  .trim().toLowerCase().max(254).email("Enter your parent’s or guardian’s email address.");

export type ParentDetails = { is_adult: boolean; parent_name: string; parent_email: string };

/** A student under 18 must name a parent or guardian, with an address that is not their own. An adult may. */
export function parseParentDetails(
  answers: { adult: unknown; name: unknown; email: unknown }, studentEmail: string,
): { value: ParentDetails } | { error: string } {
  if (typeof answers.adult !== "boolean") return { error: "Tell us whether the student is 18 or older." };
  const given = [answers.name, answers.email].some((value) => typeof value === "string" && value.trim());
  if (answers.adult && !given) return { value: { is_adult: true, parent_name: "", parent_email: "" } };
  const name = parentName.safeParse(answers.name);
  if (!name.success) return { error: name.error.issues[0].message };
  const email = parentEmail.safeParse(answers.email);
  if (!email.success) return { error: email.error.issues[0].message };
  if (email.data === studentEmail.trim().toLowerCase()) return { error: "Give your parent’s own email address, not yours." };
  return { value: { is_adult: answers.adult, parent_name: name.data, parent_email: email.data } };
}

/** A school teacher is an adult, and nobody gets reports about them. */
export const teacherParentDetails: ParentDetails = { is_adult: true, parent_name: "", parent_email: "" };

/** Subjects a teacher can tick. Any other one is typed, because schools have many more. */
export const teachingSubjects = ["Mathematics", "Mathematical Literacy", "Technical Mathematics", "Physical Sciences", "Natural Sciences"] as const;
const mostSubjects = 8;
const longestSubject = 40;

/** What a teacher teaches, read from the form. The student API checks it again in backend/content/teaching.py. */
export function teachingFromForm(form: FormData): { grades: ClassKey[]; subjects: string[]; first: StudentCurriculum } | { error: string } {
  const chosen = form.getAll("teachingGrade");
  const grades = teacherScopes.map(({ curriculum, level }) => classKey({ curriculum, academic_level: level })).filter(key => chosen.includes(key));
  const first = classScope(grades[0]);
  if (!first) return { error: "Choose at least one grade or level that you teach." };
  const names = [...form.getAll("teachingSubject"), ...String(form.get("otherSubjects") ?? "").split(",")]
    .map(name => String(name).trim().replace(/\s+/g, " ")).filter(Boolean);
  const subjects = names.filter((name, index) => names.findIndex(other => other.toLowerCase() === name.toLowerCase()) === index);
  if (!subjects.length) return { error: "Choose or write at least one subject that you teach." };
  if (subjects.length > mostSubjects) return { error: `Give at most ${mostSubjects} subjects.` };
  if (subjects.some(name => name.length < 2 || name.length > longestSubject)) return { error: `Write each subject in 2 to ${longestSubject} characters, with commas between them.` };
  return { grades, subjects, first };
}

/** The same, read from the registration form. */
export function parentDetailsFromForm(form: FormData, studentEmail: string) {
  const adult = { yes: true, no: false }[String(form.get("adult"))];
  return parseParentDetails({ adult, name: form.get("parentName"), email: form.get("parentEmail") }, studentEmail);
}

export function isMobileNumber(value: unknown): value is string {
  return registrationDetails.mobile.safeParse(value).success;
}

export type RegisteredBookingName = { firstName: string; lastName: string; fullName: string };

function cleanName(value: unknown): string {
  return typeof value === "string" ? value.trim().replace(/\s+/g, " ").slice(0, 80) : "";
}

export function registeredBookingName(metadata: Metadata): RegisteredBookingName | null {
  if (!metadata) return null;
  const fullName = cleanName(metadata.full_name) || cleanName(metadata.name);
  const names = fullName.split(" ").filter(Boolean);
  const firstName = cleanName(metadata.first_name) || cleanName(metadata.given_name) || names[0] || "";
  const lastName = cleanName(metadata.last_name) || cleanName(metadata.family_name) || names.slice(1).join(" ");
  if (firstName.length < 2 || lastName.length < 2) return null;
  if (firstName.toLowerCase() === "student" && lastName.toLowerCase() === "learner") return null;
  return { firstName, lastName, fullName: `${firstName} ${lastName}` };
}

/** The details this account still has to give. */
export function missingRegistrationDetails(metadata: Metadata, studentEmail = ""): RegistrationDetail[] {
  const details = metadata ?? {};
  const filled = (key: string) => {
    const value = details[key];
    return typeof value === "string" && value.trim().length >= 2;
  };
  const missing: RegistrationDetail[] = [];
  if (!registeredBookingName(details)) missing.push("name");
  if (!isMobileNumber(details.mobile)) missing.push("mobile");
  if (!["country", "province", "city"].every(filled)) missing.push("location");
  if (!studentCurriculum(details.curriculum, details.academic_level)) missing.push("curriculum");
  if (!filled("institution")) missing.push("institution");
  // An adult's own choice never stands in the way, so only a learner under 18 is asked again.
  if (details.is_adult !== true && "error" in parseParentDetails(
    { adult: details.is_adult, name: details.parent_name, email: details.parent_email }, studentEmail)) missing.push("parent");
  if (!filled("terms_accepted_at")) missing.push("terms");
  return missing;
}
