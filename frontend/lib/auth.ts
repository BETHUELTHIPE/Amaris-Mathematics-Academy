import type { JwtPayload } from "@supabase/supabase-js";
import { cache } from "react";
import { redirect } from "next/navigation";
import { getSupabaseConfig } from "@/lib/supabase/config";
import { createSupabaseServerClient } from "@/lib/supabase/server";

declare const __E2E_SYNTHETIC_STUDENT__: boolean;

export type StudentIdentity = {
  id: string;
  email: string;
  firstName: string;
  lastName: string;
  displayName: string;
  emailVerified: boolean;
};

function getSyntheticE2EStudent(): StudentIdentity | null {
  if (!__E2E_SYNTHETIC_STUDENT__) return null;
  return {
    id: "00000000-0000-4000-8000-000000000001",
    email: "responsive.student@example.test",
    firstName: "Responsive",
    lastName: "Student",
    displayName: "Responsive Student",
    emailVerified: true,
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

  return { student: mapClaims(data.claims, Boolean(userData.user.email_confirmed_at)), supabase };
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

export async function requireVerifiedStudent(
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

function mapClaims(claims: JwtPayload, emailVerified: boolean): StudentIdentity {
  const metadata = claims.user_metadata ?? {};
  const fullName = cleanName(metadata.full_name) || cleanName(metadata.name);
  const [fullFirst = "", ...fullRest] = fullName.split(/\s+/).filter(Boolean);
  const firstName =
    cleanName(metadata.first_name) ||
    cleanName(metadata.given_name) ||
    fullFirst ||
    "Student";
  const lastName =
    cleanName(metadata.last_name) ||
    cleanName(metadata.family_name) ||
    fullRest.join(" ");
  return {
    id: claims.sub,
    email: typeof claims.email === "string" ? claims.email : "",
    firstName,
    lastName,
    displayName: [firstName, lastName].filter(Boolean).join(" "),
    emailVerified,
  };
}

function cleanName(value: unknown): string {
  return typeof value === "string" ? value.trim().slice(0, 80) : "";
}
