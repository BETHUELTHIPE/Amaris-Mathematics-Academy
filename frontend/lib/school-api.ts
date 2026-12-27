import "server-only";

import { cache } from "react";
import { env } from "cloudflare:workers";
import { redirect } from "next/navigation";
import { getVerifiedStudentAccessToken, requireVerifiedAccount } from "@/lib/auth";
import { normalizeCmsApiBaseUrl } from "@/lib/cms-api-url";
import { fetchPrivateUpstream } from "@/lib/private-upstream";
import type { TypedLearner } from "@/lib/school-list-text";

export type SchoolState = { state: "none" } | { state: "waiting" | "refused"; school: string; place: string } | OpenSchool;

export type OpenSchool = {
  state: "open";
  school: string;
  place: string;
  name: string;
  role: "manager" | "teacher";
  levels: string[];
  join_code?: string;
  /** Whether this website can open accounts for learners that a school uploads. */
  uploads?: boolean;
  /** The grades to choose from in the learner list. */
  listed: string[];
  counts: { emails: number; agreed: number; waiting: number; stopped: number; active: number; mark: number | null; progress: number | null };
  grades: { level: string; learners: number }[];
};

export type SchoolLearner = {
  id: number;
  name: string;
  class_name: string;
  status: "waiting" | "agreed" | "stopped";
  /** The email with the learner's sign-in details. Empty when the school did not upload them. */
  invite: "" | "queued" | "sent" | "opened" | "failed";
  email: string;
  student_number: string;
  level: string;
  curriculum: string;
  mark: number | null;
  marked: number;
  attended: number;
  missed: number;
  progress: number | null;
  courses: number;
  last_seen: string | null;
};

export type LearnersPage = { learners: SchoolLearner[]; found: number; page: number; pages: number };

export type LearnerDetail = {
  learner: SchoolLearner;
  classes: { at: string; topic: string; tutor: string; attendance: string; homework: string; score: number | null; coming: boolean }[];
  courses: { title: string; progress: number; status: string }[];
};

export type SchoolPerson = {
  id: number; name: string; email: string; role: "manager" | "teacher"; levels: string[]; signed_in: boolean; you: boolean;
};

/** An answer from the school service that the person can read. */
export class SchoolApiError extends Error {
  constructor(public readonly status: number, message: string, public readonly problems: string[] = []) { super(message); }
}

const unavailable = "School accounts are not available right now. Please try again shortly.";

export async function schoolRequest(path: string, method: "GET" | "POST" | "DELETE" = "GET", data?: unknown): Promise<Response> {
  const token = await getVerifiedStudentAccessToken();
  if (!token) throw new SchoolApiError(401, "Your session has ended. Please sign in again.");
  const configured = (env as unknown as { CMS_API_URL?: string }).CMS_API_URL || process.env.CMS_API_URL;
  if (!configured) throw new SchoolApiError(503, unavailable);
  const upload = data instanceof FormData;
  let response: Response;
  try {
    response = await fetchPrivateUpstream(`${normalizeCmsApiBaseUrl(configured)}/school/${path}`, {
      method,
      headers: {
        Accept: "application/json, */*",
        Authorization: `Bearer ${token}`,
        ...(data === undefined || upload ? {} : { "Content-Type": "application/json" }),
      },
      ...(data === undefined ? {} : { body: upload ? data : JSON.stringify(data) }),
      cache: "no-store",
      signal: AbortSignal.timeout(upload ? 60_000 : 20_000),
    });
  } catch {
    throw new SchoolApiError(503, unavailable);
  }
  if (response.ok) return response;
  // Only sentences the school service wrote for people are shown.
  const body = await response.json().catch(() => null) as { detail?: unknown; problems?: unknown } | null;
  const known = [403, 409].includes(response.status) && typeof body?.detail === "string";
  const message = known ? String(body?.detail).slice(0, 250)
    : response.status === 400 ? "Check the details and try again."
      : response.status === 404 ? "This learner does not share their progress with your school." : unavailable;
  const problems = response.status === 400 && Array.isArray(body?.problems) ? body.problems.map((problem) => String(problem).slice(0, 300)) : [];
  throw new SchoolApiError(response.status, message, problems);
}

async function read<T>(path: string): Promise<T> {
  return (await schoolRequest(path)).json() as Promise<T>;
}

export const getSchool = cache(async () => read<SchoolState>(""));

/** The signed-in person's open school. Anyone else goes to the page that explains what to do. */
export async function requireSchool(path: string): Promise<OpenSchool> {
  await requireVerifiedAccount(path);
  const school = await getSchool();
  if (school.state !== "open") redirect("/school");
  return school;
}

export function learnerQuery(params: { q?: string; level?: string; status?: string; page?: string }): URLSearchParams {
  const query = new URLSearchParams();
  if (params.q?.trim()) query.set("q", params.q.trim().slice(0, 120));
  if (params.level) query.set("level", params.level.slice(0, 100));
  if (params.status && ["waiting", "agreed", "stopped"].includes(params.status)) query.set("status", params.status);
  if (params.page && /^[1-9]\d{0,2}$/.test(params.page)) query.set("page", params.page);
  return query;
}

export const getLearners = (query: URLSearchParams) => read<LearnersPage>(`learners/?${query}`);
export const getLearner = (id: string) => read<LearnerDetail>(`learners/${id}/`);
export const getTutors = () => read<{ grade: string; tutors: { name: string; number: string }[] }[]>("tutors/");
export const getPeople = () => read<SchoolPerson[]>("staff/");

export async function addLearners(learners: TypedLearner[]) {
  const response = await schoolRequest("learners/", "POST", { learners });
  return response.json() as Promise<{ added: number; updated: number; wrong: string[] }>;
}
