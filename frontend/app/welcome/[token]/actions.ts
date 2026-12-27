"use server";

import { redirect } from "next/navigation";
import { openStudentAccount } from "@/lib/student-welcome";
import { createSupabaseServerClient } from "@/lib/supabase/server";

export type WelcomeState = { problem: string; exists?: boolean };

/** Opens the account with the chosen password and signs the learner in. */
export async function choosePassword(_: WelcomeState, form: FormData): Promise<WelcomeState> {
  const password = String(form.get("password") ?? "");
  if (password !== String(form.get("confirmPassword") ?? "")) return { problem: "The two passwords are not the same." };
  if (form.get("terms") !== "on") return { problem: "Accept the Terms and Privacy Policy." };
  const opened = await openStudentAccount(String(form.get("token") ?? ""), password);
  if ("problem" in opened) return opened;
  let signedIn = false;
  try {
    const supabase = await createSupabaseServerClient();
    signedIn = !(await supabase.auth.signInWithPassword({ email: opened.email, password })).error;
  } catch {
    // The account is open. The learner signs in on the next page instead.
  }
  redirect(signedIn ? "/dashboard" : "/login");
}
