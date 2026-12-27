"use server";

import { redirect } from "next/navigation";
import { requireVerifiedStudent } from "@/lib/auth";
import { answerSchool } from "@/lib/student-api";

export async function joinSchool(form: FormData): Promise<never> {
  const code = String(form.get("code") ?? "").slice(0, 20);
  const path = `/join-school/${encodeURIComponent(code)}`;
  await requireVerifiedStudent(path);
  if (form.get("agree") !== "on") redirect(`${path}?error=${encodeURIComponent("Tick the box to say that you agree.")}`);
  const saved = await answerSchool({ code, agrees: true }).then(() => true, () => false);
  if (!saved) redirect(`${path}?error=${encodeURIComponent("Your answer could not be saved. Please try again shortly.")}`);
  redirect("/dashboard/learning-profile#schools");
}
