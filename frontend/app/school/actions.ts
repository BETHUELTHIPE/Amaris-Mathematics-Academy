"use server";

import { redirect } from "next/navigation";
import { requireVerifiedAccount } from "@/lib/auth";
import { addLearners, SchoolApiError, schoolRequest } from "@/lib/school-api";
import { MAX_LEARNERS_AT_ONCE, readLearnerList } from "@/lib/school-list-text";
import { schoolCode } from "@/lib/student-registration";

function go(path: string, kind: "saved" | "error", message: string): never {
  redirect(`${path}?${kind}=${encodeURIComponent(message.slice(0, 400))}`);
}

/** Does one change and returns to the page with what happened. */
async function change(path: string, done: string, work: () => Promise<unknown>): Promise<never> {
  await requireVerifiedAccount(path);
  let problem = "";
  try {
    await work();
  } catch (error) {
    problem = error instanceof SchoolApiError ? error.message : "Your change could not be saved. Please try again.";
  }
  return problem ? go(path, "error", problem) : go(path, "saved", done);
}

const text = (form: FormData, name: string) => String(form.get(name) ?? "").trim();

function wholeNumber(form: FormData, name: string): number {
  const value = Number(form.get(name));
  if (!Number.isSafeInteger(value) || value <= 0) throw new SchoolApiError(400, "Refresh the page and try again.");
  return value;
}

export async function applyForSchool(form: FormData): Promise<never> {
  const code = schoolCode(form.get("schoolCode"));
  if (!code) go("/school", "error", "Type part of your school's name, then choose it from the list.");
  return change("/school", "Thank you. We will check your request and email you.", () => schoolRequest("apply/", "POST", {
    school_code: code, name: text(form, "name"), position: text(form, "position"), phone: text(form, "phone"),
    permission: form.get("permission") === "on",
  }));
}

export async function addLearnersAction(form: FormData): Promise<never> {
  await requireVerifiedAccount("/school");
  const { learners, unread } = readLearnerList(text(form, "learners"));
  if (!learners.length) go("/school", "error", "Write one learner on each line, with their email address.");
  if (learners.length > MAX_LEARNERS_AT_ONCE) go("/school", "error", `Add up to ${MAX_LEARNERS_AT_ONCE} learners at a time.`);
  let result;
  try {
    result = await addLearners(learners);
  } catch (error) {
    go("/school", "error", error instanceof SchoolApiError ? error.message : "The learners could not be added. Please try again.");
  }
  const skipped = [...unread, ...result.wrong];
  const done = [`${result.added} added.`, result.updated ? `${result.updated} already on your list.` : "",
    skipped.length ? `${skipped.length} without a correct email address: ${skipped.slice(0, 5).join("; ")}${skipped.length > 5 ? "…" : ""}` : ""];
  return go("/school", skipped.length && !result.added ? "error" : "saved", done.filter(Boolean).join(" "));
}

export async function removeLearnerAction(form: FormData): Promise<never> {
  return change("/school", "The learner is off your list.", () => schoolRequest(`learners/${wholeNumber(form, "learner")}/`, "DELETE"));
}

export async function sendAgainAction(form: FormData): Promise<never> {
  return change("/school", "We are sending this learner a new email. The link in the old one no longer works.", () => schoolRequest(`learners/${wholeNumber(form, "learner")}/invite/`, "POST"));
}

export async function newJoinCodeAction(): Promise<never> {
  return change("/school", "Your school has a new link. The old one no longer works.", () => schoolRequest("join-code/", "POST"));
}

export async function addPersonAction(form: FormData): Promise<never> {
  return change("/school/people", "Added. We email them how to sign in.", () => schoolRequest("staff/", "POST", {
    name: text(form, "name"), email: text(form, "email"), role: text(form, "role") === "manager" ? "manager" : "teacher",
    levels: form.getAll("levels").map(String),
  }));
}

export async function removePersonAction(form: FormData): Promise<never> {
  return change("/school/people", "This person can no longer sign in to your school.", () => schoolRequest(`staff/${wholeNumber(form, "person")}/`, "DELETE"));
}
