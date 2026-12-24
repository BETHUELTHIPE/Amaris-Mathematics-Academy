"use server";

import { resolveCurriculumFields } from "@/lib/school-curriculum.mjs";
import { redirect } from "next/navigation";
import { answerTutorBooking, changeTutorZoomLink, createTutorSlot, TutorApiError, updateTutorSlot, saveTutorAcademicRecord, type TutorAcademicRecord, type SlotInput } from "@/lib/tutor-api";
import { createSupabaseServerClient } from "@/lib/supabase/server";
import { hasVerifiedAccountEmail } from "@/lib/verified-account-email";

function cleanStart(value: string): string {
  // Native datetime-local fields have no timezone. Amaris sessions use SAST (UTC+02:00).
  if (!/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}$/.test(value)) throw new Error("Enter a valid start date and time.");
  const date = new Date(`${value}:00+02:00`);
  if (Number.isNaN(date.getTime())) throw new Error("Enter a valid start date and time.");
  return date.toISOString();
}

function zoomLink(form: FormData): string {
  // Django decides whether students can join with the link; a cut-off link would never work.
  const link = String(form.get("zoom_join_url") || "").trim();
  if (!link.startsWith("https://") || link.length > 200) throw new Error("Enter a secure Zoom meeting link.");
  return link;
}

function passcodeNote(link: string): string {
  return /\/[jw]\/\d/.test(link) && !/[?&]pwd=/.test(link)
    ? " Your link has no passcode in it. If your meeting needs one, change it to the full invite link."
    : "";
}

function slotInput(form: FormData): SlotInput {
  const { programme, subject, level } = resolveCurriculumFields(form, false);
  const duration = Number(form.get("duration_hours"));
  const zoom = zoomLink(form);
  if (!["caps", "ieb", "tvet", "university"].includes(programme)) throw new Error("Choose a programme.");
  if (!["mathematics", "mathematical_literacy"].includes(subject)) throw new Error("Choose a subject.");
  if (level.length < 2) throw new Error("Enter the grade or academic level.");
  if (!Number.isInteger(duration) || duration < 1 || duration > 24) {
    throw new Error("Choose between 1 and 24 whole hours.");
  }
  return {
    programme,
    subject,
    level,
    starts_at: cleanStart(String(form.get("starts_at") || "")),
    duration_hours: duration,
    zoom_join_url: zoom,
    is_active: form.get("is_active") === "on",
  };
}

function failureMessage(error: unknown): string {
  return error instanceof TutorApiError || error instanceof Error
    ? error.message.slice(0, 180)
    : "Unable to save the session.";
}

function go(message: string, kind: "success" | "error") {
  redirect(`/tutor/dashboard?${kind}=${encodeURIComponent(message)}`);
}

export async function createTutorSlotAction(form: FormData): Promise<void> {
  let errorMessage = "";
  try {
    await createTutorSlot(slotInput(form));
  } catch (error) {
    errorMessage = failureMessage(error);
  }
  if (errorMessage) go(errorMessage, "error");
  go("Your tutor availability has been published.", "success");
}

export async function updateTutorSlotAction(form: FormData): Promise<void> {
  let errorMessage = "";
  const id = Number(form.get("slot_id"));
  if (!Number.isSafeInteger(id) || id <= 0) go("Invalid tutor slot.", "error");
  try {
    await updateTutorSlot(id, slotInput(form));
  } catch (error) {
    errorMessage = failureMessage(error);
  }
  if (errorMessage) go(errorMessage, "error");
  go("Your session has been updated.", "success");
}

export async function pauseTutorSlotAction(form: FormData): Promise<void> {
  let errorMessage = "";
  const id = Number(form.get("slot_id"));
  if (!Number.isSafeInteger(id) || id <= 0) go("Invalid tutor slot.", "error");
  try {
    await updateTutorSlot(id, { is_active: false });
  } catch (error) {
    errorMessage = failureMessage(error);
  }
  if (errorMessage) go(errorMessage, "error");
  go("Your availability has been paused.", "success");
}

export async function answerBookingAction(form: FormData): Promise<void> {
  const reference = String(form.get("reference") || "");
  const accept = form.get("answer") === "accept";
  let errorMessage = "";
  let note = "";
  try {
    if (!reference || reference.length > 100) throw new Error("Booking not found.");
    if (accept) {
      const zoom = zoomLink(form);
      await answerTutorBooking(reference, { accept, zoom_join_url: zoom });
      note = passcodeNote(zoom);
    } else {
      const parts = [form.get("reason"), form.get("reason_details")].map((part) => String(part || "").trim());
      await answerTutorBooking(reference, { accept, reason: parts.filter(Boolean).join(" ").slice(0, 500) });
    }
  } catch (error) {
    errorMessage = failureMessage(error);
  }
  if (errorMessage) go(errorMessage, "error");
  go(accept
    ? `Booking accepted. The student has been asked to pay, and the time is held.${note}`
    : "Booking declined. Your reason will be sent to the student.", "success");
}

export async function changeZoomLinkAction(form: FormData): Promise<void> {
  const reference = String(form.get("reference") || "");
  let errorMessage = "";
  let note = "";
  try {
    if (!reference || reference.length > 100) throw new Error("Booking not found.");
    const zoom = zoomLink(form);
    await changeTutorZoomLink(reference, zoom);
    note = passcodeNote(zoom);
  } catch (error) {
    errorMessage = failureMessage(error);
  }
  if (errorMessage) go(errorMessage, "error");
  go(`Zoom link changed. A student who has paid is emailed the new link.${note}`, "success");
}

export async function tutorLoginAction(form: FormData): Promise<void> {
  const email = String(form.get("email") || "").trim().toLowerCase();
  const password = String(form.get("password") || "");
  if (!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email) || !password) {
    redirect("/tutor/login?error=credentials");
  }
  let credentialsInvalid = false;
  let verificationRequired = false;
  try {
    const supabase = await createSupabaseServerClient();
    const { error } = await supabase.auth.signInWithPassword({ email, password });
    credentialsInvalid = Boolean(error);
    verificationRequired = error?.code === "email_not_confirmed";
    if (!credentialsInvalid) {
      verificationRequired = !(await hasVerifiedAccountEmail(supabase.auth));
    }
  } catch {
    redirect("/tutor/login?error=unavailable");
  }
  if (verificationRequired) {
    redirect(`/tutor/verify-email?email=${encodeURIComponent(email)}&error=${encodeURIComponent("Verify your email before tutor login.")}`);
  }
  if (credentialsInvalid) redirect("/tutor/login?error=credentials");
  redirect("/tutor/dashboard");
}

export async function saveTutorAcademicAction(form: FormData): Promise<void> {
  const reference = String(form.get("reference") || "");
  const attendance = String(form.get("attendance") || "");
  const homework = String(form.get("homework") || "");
  const raw = String(form.get("score") || "").trim();
  const score = raw === "" ? null : Number(raw);
  if (!reference || reference.length > 100 || !["", "attended", "missed", "excused"].includes(attendance) ||
      !["", "assigned", "submitted"].includes(homework) ||
      (score !== null && (!Number.isInteger(score) || score < 0 || score > 100))) {
    go("Enter valid academic results.", "error");
  }
  let errorMessage = "";
  try {
    await saveTutorAcademicRecord(reference, { attendance, homework, score } as TutorAcademicRecord);
  } catch (error) {
    errorMessage = failureMessage(error);
  }
  if (errorMessage) go(errorMessage, "error");
  go("Academic results saved.", "success");
}
