"use server";

import { redirect } from "next/navigation";
import { requireVerifiedStudent } from "@/lib/auth";
import { getStudentCurriculum, saveStudentCurriculum } from "@/lib/student-api";
import { studentCurriculum } from "@/lib/student-curriculum";

const path = "/dashboard/learning-profile";
function reject(message: string): never {
  redirect(`${path}?error=${encodeURIComponent(message)}`);
}

export async function selectStudentCurriculum(form: FormData): Promise<never> {
  await requireVerifiedStudent(path);
  const scope = studentCurriculum(form.get("curriculum"), form.get("academicLevel"));
  if (!scope) reject("Choose a curriculum and one of its available grades or levels.");
  const existing = await getStudentCurriculum().catch(() => undefined);
  if (existing === undefined) reject("Your profile is temporarily unavailable. Please try again.");
  if (existing) redirect(path);

  let saved = false;
  try {
    await saveStudentCurriculum(scope);
    saved = true;
  } catch {
    // The request may have succeeded before the connection closed. A reload
    // displays the saved assignment and does not retry the write automatically.
  }
  if (!saved) reject("We could not confirm the change. Check the saved profile before retrying.");
  redirect("/dashboard");
}
