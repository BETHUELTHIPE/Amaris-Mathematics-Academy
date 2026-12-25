"use server";

import { redirect } from "next/navigation";
import { parentPage } from "@/lib/parent-reports";

export async function answerParentReports(form: FormData): Promise<never> {
  const token = String(form.get("token") ?? "");
  const agrees = form.get("answer") === "agree";
  const page = `/parent-reports/${encodeURIComponent(token)}`;
  if (agrees && form.get("guardian") !== "on") redirect(`${page}?error=tick`);
  const saved = await parentPage(token, agrees).catch(() => undefined);
  redirect(saved === undefined ? `${page}?error=saving` : page);
}
