"use server";

import { redirect } from "next/navigation";
import { requestLiveClass, type LiveClassRequestResult } from "@/lib/student-api";
import type { LiveClassRequestState } from "./state";

function text(form: FormData, name: string, limit: number): string {
  return String(form.get(name) ?? "").trim().slice(0, limit);
}

/** The time in the form is South African time; a suggested time already carries its zone. */
function chosenStart(form: FormData): string | null {
  const picked = text(form, "pick_time", 40);
  const date = text(form, "date", 10);
  const time = text(form, "time", 5);
  const start = new Date(picked || (/^\d{4}-\d{2}-\d{2}$/.test(date) && /^\d{2}:\d{2}$/.test(time) ? `${date}T${time}:00+02:00` : ""));
  return Number.isNaN(start.getTime()) ? null : start.toISOString();
}

export async function requestLiveClassAction(
  _previous: LiveClassRequestState,
  form: FormData,
): Promise<LiveClassRequestState> {
  const problem = (error: string): LiveClassRequestState => ({ error, suggestedTimes: [], freeTutors: [] });
  const startsAt = chosenStart(form);
  if (!startsAt) return problem("Choose the day and time for your class.");
  const hours = Number(form.get("hours"));
  if (!Number.isInteger(hours) || hours < 1 || hours > 24) return problem("Choose between 1 and 24 hours.");
  const tutor = text(form, "pick_tutor", 12) || text(form, "tutor", 12);

  let result: LiveClassRequestResult;
  try {
    result = await requestLiveClass({
      tutor_id: /^[1-9]\d*$/.test(tutor) ? Number(tutor) : null,
      programme: text(form, "programme", 20),
      subject: text(form, "subject", 32),
      level: text(form, "level", 80),
      topic: text(form, "topic", 180),
      starts_at: startsAt,
      duration_hours: hours,
      idempotency_key: text(form, "attempt", 64),
      recording_agreed: form.get("recording") === "agreed",
    });
  } catch {
    return problem("Your booking could not be sent just now. Try again in a moment.");
  }
  if ("error" in result) return result;
  redirect(`/book-online-live-class/confirmation?reference=${encodeURIComponent(result.reference)}`);
}
