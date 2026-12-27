import "server-only";

import { env } from "cloudflare:workers";
import { normalizeCmsApiBaseUrl } from "@/lib/cms-api-url";

export type Welcome = { name: string; school: string; email: string; student_number: string; level: string };

async function ask(token: string, data?: { password: string; terms: boolean }): Promise<Response> {
  const base = (env as unknown as { CMS_API_URL?: string }).CMS_API_URL || process.env.CMS_API_URL;
  if (!base) throw new Error("The welcome page is not configured.");
  return fetch(`${normalizeCmsApiBaseUrl(base)}/student/welcome/${token}/`, {
    ...(data ? { method: "POST", body: JSON.stringify(data) } : {}),
    headers: { Accept: "application/json", ...(data ? { "Content-Type": "application/json" } : {}) },
    cache: "no-store",
    redirect: "manual",
    signal: AbortSignal.timeout(15_000),
  });
}

const real = (token: string) => /^[\w-]{20,100}$/.test(token);

/** The learner behind the private link in a school's email. `null` means the link does not work any more. */
export async function welcomePage(token: string): Promise<Welcome | null> {
  if (!real(token)) return null;
  const response = await ask(token);
  if (response.status === 404) return null;
  if (!response.ok) throw new Error(`The welcome page did not answer (${response.status}).`);
  return response.json() as Promise<Welcome>;
}

/** Opens the learner's account with the password they chose. */
export async function openStudentAccount(token: string, password: string): Promise<{ email: string } | { problem: string; exists?: boolean }> {
  if (!real(token)) return { problem: "This link does not work any more. Ask your school to send it again." };
  const response = await ask(token, { password, terms: true }).catch(() => null);
  const body = await response?.json().catch(() => null) as { email?: string; detail?: string; exists?: boolean } | null;
  if (response?.status === 201 && body?.email) return { email: body.email };
  if (response?.status === 409 && body?.detail) return { problem: body.detail, exists: body.exists };
  if (response?.status === 400) return { problem: "Use 12 to 72 characters with a capital letter, a small letter, a number and a symbol." };
  return { problem: "Your account could not be opened. Please try again shortly." };
}
