import type { User } from "@supabase/supabase-js";
import { cache } from "react";
import { redirect } from "next/navigation";
import { getSupabaseConfig } from "@/lib/supabase/config";
import { createSupabaseServerClient } from "@/lib/supabase/server";
import { isMobileNumber, missingRegistrationDetails, type RegistrationDetail } from "./student-registration";

declare const __E2E_SYNTHETIC_STUDENT__: boolean;

export type StudentIdentity = {
  id: string;
  email: string;
  firstName: string;
  lastName: string;
  displayName: string;
  fullName: string | null;
  mobile: string | null;
  emailVerified: boolean;
  missingDetails: RegistrationDetail[];
};

function getSyntheticE2EStudent(): StudentIdentity | null {
  if (!__E2E_SYNTHETIC_STUDENT__) return null;
  return {
    id: "00000000-0000-4000-8000-000000000001",
    email: "responsive.student@example.test",
    firstName: "Responsive",
    lastName: "Student",
    displayName: "Responsive Student",
    fullName: "Responsive Student",
    mobile: "+12025550142",
    emailVerified: true,
    missingDetails: [],
  };
}

// Request-local only: share the already verified Supabase client across
// the shell, Library, subscriptions and student reads. Never share a token
// between students or persist any authorization result.
const getAuthoritativeStudent = cache(async () => {
  if (!getSupabaseConfig()) return null;

  const supabase = await createSupabaseServerClient();
  const { data, error } = await supabase.auth.getClaims();

  if (error || !data?.claims) return null;

  // Supabase access-token claims do not consistently expose email_verified.
  // Verify the authoritative user record before allowing private course access.
  const { data: userData, error: userError } = await supabase.auth.getUser();
  if (userError || !userData.user || userData.user.id !== data.claims.sub) {
    return null;
  }

  return { student: mapUser(userData.user), supabase };
});

export const getStudentIdentity = cache(async (): Promise<StudentIdentity | null> => {
  return getSyntheticE2EStudent() ?? (await getAuthoritativeStudent())?.student ?? null;
});

export const getVerifiedStudentAccessToken = cache(async (): Promise<string | null> => {
  const verified = await getAuthoritativeStudent();
  if (!verified?.student.emailVerified) return null;
  const { data, error } = await verified.supabase.auth.getSession();
  if (error || data.session?.user.id !== verified.student.id) return null;
  return data.session.access_token || null;
});

/**
 * An AI Tutor API request needs one request-local token snapshot. Use getSession
 * only to load the candidate token; the Auth server verifies that exact token
 * before this code accepts the identity. Django independently verifies paid
 * access and file ownership on the upstream request.
 */
export async function getVerifiedStudentRequestToken(): Promise<string | null> {
  if (!getSupabaseConfig()) return null;
  const supabase = await createSupabaseServerClient();
  const { data, error } = await supabase.auth.getSession();
  const session = data.session;
  if (error || !session?.access_token || !session.user?.id) return null;
  const { data: current, error: lookupError } = await supabase.auth.getUser(session.access_token);
  if (lookupError || current.user?.id !== session.user.id || !current.user.email_confirmed_at) return null;
  return session.access_token;
}

/** Someone signed in with a verified email, whether or not their registration is complete. */
export async function requireVerifiedAccount(
  returnTo = "/dashboard",
): Promise<StudentIdentity> {
  const student = await getStudentIdentity();
  if (!student) {
    redirect(`/login?next=${encodeURIComponent(safeRelativePath(returnTo))}`);
  }
  if (!student.emailVerified) {
    redirect(`/verify-email?email=${encodeURIComponent(student.email)}`);
  }
  return student;
}

/** A registered student. Anyone with details missing gives those first, then returns to `returnTo`. */
export async function requireVerifiedStudent(
  returnTo = "/dashboard",
): Promise<StudentIdentity> {
  const student = await requireVerifiedAccount(returnTo);
  if (student.missingDetails.length) {
    redirect(`/account/complete-profile?next=${encodeURIComponent(safeRelativePath(returnTo))}`);
  }
  return student;
}

export function safeRelativePath(value: string | null | undefined): string {
  if (!value || !value.startsWith("/") || value.startsWith("//")) {
    return "/dashboard";
  }

  let url: URL;
  try {
    url = new URL(value, "https://app.local");
  } catch {
    return "/dashboard";
  }

  if (url.origin !== "https://app.local") return "/dashboard";
  if (
    [
      "/login",
      "/register",
      "/forgot-password",
      "/reset-password",
      "/verify-email",
      "/session-expired",
    ].includes(url.pathname) ||
    url.pathname.startsWith("/auth/")
  ) {
    return "/dashboard";
  }

  return `${url.pathname}${url.search}${url.hash}`;
}

function mapUser(user: User): StudentIdentity {
  // Registration saves these fields on the Auth account. Use the verified
  // provider response, not potentially stale metadata in the session JWT.
  const metadata = user.user_metadata ?? {};
  const fullName = cleanName(metadata.full_name) || cleanName(metadata.name);
  const [fullFirst = "", ...fullRest] = fullName.split(/\s+/).filter(Boolean);
  const firstName =
    cleanName(metadata.first_name) ||
    cleanName(metadata.given_name) ||
    fullFirst;
  const lastName =
    cleanName(metadata.last_name) ||
    cleanName(metadata.family_name) ||
    fullRest.join(" ");
  const registeredName = [firstName, lastName].filter(Boolean).join(" ");
  return {
    id: user.id,
    email: user.email ?? "",
    firstName: firstName || "Student",
    lastName,
    displayName: registeredName || "Student",
    fullName: registeredName || null,
    mobile: isMobileNumber(metadata.mobile) ? metadata.mobile.trim() : null,
    emailVerified: Boolean(user.email_confirmed_at),
    missingDetails: missingRegistrationDetails(metadata, user.email),
  };
}

function cleanName(value: unknown): string {
  return typeof value === "string" ? value.trim().slice(0, 80) : "";
}
