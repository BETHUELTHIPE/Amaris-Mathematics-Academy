"use server";

import { redirect } from "next/navigation";
import { saveStudentProgress } from "@/lib/student-api";

const percent = (value: FormDataEntryValue | null) => Math.min(100, Math.max(0, Number(value ?? 0) || 0));

export async function saveLessonProgressAction(formData: FormData) {
  const courseSlug = String(formData.get("courseSlug") ?? "");
  const lessonSlug = String(formData.get("lessonSlug") ?? "");
  const done = formData.get("done") === "1";
  const nextLessonSlug = done ? String(formData.get("nextLessonSlug") ?? "") : "";

  // After a finished lesson the student carries on from the start of the next one.
  await saveStudentProgress({
    courseSlug,
    lessonSlug: nextLessonSlug || lessonSlug,
    positionSeconds: done ? 0 : Math.max(0, Number(formData.get("positionSeconds") ?? 0) || 0),
    progressPercent: percent(formData.get(done ? "progressWhenDone" : "progressPercent")),
  });
  redirect(nextLessonSlug
    ? `/learn/${encodeURIComponent(courseSlug)}/${encodeURIComponent(nextLessonSlug)}`
    : "/dashboard?progress_saved=1");
}
