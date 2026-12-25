import { z } from "zod";
import { studentCurriculum } from "./student-curriculum";

/**
 * Every detail a student must give before they are registered. The form, the
 * page a Google student completes, and the private pages all use these rules.
 * The student API checks the same rules in backend/content/authentication.py.
 */

/** 7 to 15 digits, with an optional + and spaces, brackets or dashes between them. */
export const mobilePattern = "\\+?(?:[ \\(\\)\\-]*[0-9]){7,15}[ \\(\\)\\-]*";
export const mobileMessage = "Enter a valid cell number, for example 071 234 5678.";
export const institutionHint = "Not at a school or college? Write “Private learner”.";
const mobileRule = new RegExp(`^${mobilePattern}$`);

const text = (message: string, maximum: number, tooLong: string) =>
  z.string({ message }).trim().min(2, message).max(maximum, tooLong);

export const registrationDetails = {
  firstName: text("Enter your first name.", 80, "Your first name must be 80 characters or fewer."),
  lastName: text("Enter your last name.", 80, "Your last name must be 80 characters or fewer."),
  mobile: z.string({ message: mobileMessage }).trim().max(24, mobileMessage).regex(mobileRule, mobileMessage),
  institution: text("Enter your school, college or university.", 120, "Your school name must be 120 characters or fewer."),
};

export type RegistrationDetail = "name" | "mobile" | "location" | "curriculum" | "institution" | "terms";
type Metadata = Record<string, unknown> | null | undefined;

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
export function missingRegistrationDetails(metadata: Metadata): RegistrationDetail[] {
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
  if (!filled("terms_accepted_at")) missing.push("terms");
  return missing;
}
