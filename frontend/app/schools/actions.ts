"use server";

import { redirect } from "next/navigation";
import { z } from "zod";
import { getSiteUrl } from "@/lib/supabase/config";
import { createSupabaseServerClient } from "@/lib/supabase/server";
import { hasVerifiedAccountEmail } from "@/lib/verified-account-email";

const person = z.object({
  firstName: z.string().trim().min(2).max(80),
  lastName: z.string().trim().min(2).max(80),
  email: z.string().trim().toLowerCase().email(),
  password: z.string().min(12).max(72).regex(/[a-z]/).regex(/[A-Z]/).regex(/[0-9]/).regex(/[^A-Za-z0-9]/),
  confirmPassword: z.string(),
  terms: z.literal("on"),
}).refine((values) => values.password === values.confirmPassword);
const confirmed = () => ({ emailRedirectTo: `${getSiteUrl()}/auth/confirm?next=/school` });

function verify(email: string, key: "sent" | "error", value: string): never {
  redirect(`/schools/verify?${new URLSearchParams({ email, [key]: value })}`);
}

/** A sign-in for someone who works at a school. It opens no school: the academy approves each one. */
export async function registerSchoolPerson(form: FormData): Promise<never> {
  const parsed = person.safeParse(Object.fromEntries(form));
  if (!parsed.success) redirect(`/schools/register?${new URLSearchParams({ error: "Check your name, email address and password, and accept the Terms and Privacy Policy." })}`);
  const { email, password, firstName, lastName } = parsed.data;
  let failed = false;
  try {
    const supabase = await createSupabaseServerClient();
    const { error } = await supabase.auth.signUp({ email, password, options: {
      ...confirmed(), data: { first_name: firstName, last_name: lastName, terms_accepted_at: new Date().toISOString() },
    } });
    // The same answer for a new and a known address, so that nobody can find out who has an account.
    failed = Boolean(error && !["user_already_exists", "email_exists"].includes(error.code ?? ""));
  } catch { failed = true; }
  if (failed) redirect(`/schools/register?${new URLSearchParams({ error: "Your sign-in could not be created. Please try again shortly, or sign in if you already have one." })}`);
  return verify(email, "sent", "1");
}

export async function verifySchoolPerson(form: FormData): Promise<never> {
  const email = String(form.get("email") ?? "").trim().toLowerCase();
  const token = String(form.get("token") ?? "").replace(/\s/g, "");
  if (!/^\d{6}$/.test(token)) return verify(email, "error", "Enter the six-digit code from your email.");
  let verified = false;
  try {
    const supabase = await createSupabaseServerClient();
    const { data, error } = await supabase.auth.verifyOtp({ email, token, type: "signup" });
    verified = !error && Boolean(data.session) && await hasVerifiedAccountEmail(supabase.auth);
  } catch { /* The same message as for a wrong code. */ }
  return verified ? redirect("/school") : verify(email, "error", "That code is wrong or has expired. Ask for a new code and try again.");
}

export async function resendSchoolCode(form: FormData): Promise<never> {
  const email = String(form.get("email") ?? "").trim().toLowerCase();
  let failed = false;
  try {
    const supabase = await createSupabaseServerClient();
    failed = Boolean((await supabase.auth.resend({ type: "signup", email, options: confirmed() })).error);
  } catch { failed = true; }
  return failed ? verify(email, "error", "A new code could not be sent. Please try again in a few minutes.") : verify(email, "sent", "1");
}
