"use server";

import { redirect } from "next/navigation";
import { requireVerifiedStudent } from "@/lib/auth";
import { changeStudentParent } from "@/lib/student-api";
import { parseParentDetails } from "@/lib/student-registration";

const page = "/dashboard/account";

async function change(parent: { name: string; email: string } | null): Promise<never> {
  const problem = await changeStudentParent(parent).catch(() => "Your change could not be saved. Please try again shortly.");
  redirect(problem ? `${page}?parentError=${encodeURIComponent(problem)}#account-parent` : `${page}?parent=saved#account-parent`);
}

export async function saveParentAction(form: FormData): Promise<never> {
  const student = await requireVerifiedStudent(page);
  const parent = parseParentDetails({ adult: false, name: form.get("parentName"), email: form.get("parentEmail") }, student.email);
  if ("error" in parent) redirect(`${page}?parentError=${encodeURIComponent(parent.error)}#account-parent`);
  return change({ name: parent.value.parent_name, email: parent.value.parent_email });
}

export async function removeParentAction(): Promise<never> {
  await requireVerifiedStudent(page);
  return change(null);
}
