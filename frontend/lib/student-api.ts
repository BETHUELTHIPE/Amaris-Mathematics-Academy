import { studentCurriculum, type StudentCurriculum } from "@/lib/student-curriculum";
import { fetchPrivateUpstream } from "@/lib/private-upstream";
import { cache } from "react";
import { env } from "cloudflare:workers";
import { normalizeCmsApiBaseUrl } from "@/lib/cms-api-url";
import { readTogether } from "@/lib/read-together";
import { getVerifiedStudentAccessToken, requireVerifiedAccount } from "@/lib/auth";
import { visualTestCourses, visualTestOrders } from "@/lib/student-workflow-e2e-fixtures";

declare const __E2E_SYNTHETIC_STUDENT__: boolean;
declare const __E2E_SYNTHETIC_WORKFLOWS__: boolean;

export type ResumeState = {
  course_slug: string;
  enrollment_status: string;
  progress_percent: number;
  last_position_seconds: number;
  last_lesson: null | {
    id: number;
    slug: string;
    title: string;
    module: string;
  };
  progress_updated_at: string | null;
};

export type StudentCourse = {
  course: { slug: string; title: string; first_lesson_slug?: string };
  resume: ResumeState;
};

export type StudentOrder = {
  kind: "course" | "live_class" | "video_request";
  reference: string;
  title: string;
  detail: string;
  amount: string;
  currency: string;
  status: string;
  status_label: string;
  created_at: string;
  paid_at: string | null;
  invoice_number: string | null;
  invoice_ready: boolean;
  refunded_amount?: string | null;
  href: string;
};

export type StudentNotification = {
  id: string;
  category: "payment" | "live_class" | "video_request";
  title: string;
  message: string;
  delivery_status: string;
  occurred_at: string;
  href: string;
};

export type StudentPaymentStatus = {
  payment_reference: string;
  status: string;
  course_slug: string;
  course_title: string;
  processing: boolean;
  needs_review: boolean;
  refunded_amount?: string | null;
  paid_at: string | null;
  enrollment_status: string | null;
};

export type CheckoutSession = {
  payment_reference: string;
  status: string;
  gateway_url: string;
  fields: Record<string, string>;
  course: { slug: string; title: string };
};

export type LiveClassCheckoutSession = {
  booking_reference: string;
  status: string;
  gateway_url: string;
  test_mode?: boolean;
  fields: Record<string, string>;
  booking: {
    programme: string;
    subject: string;
    level: string;
    topic: string;
    tutor: string;
    student_name: string;
    starts_at: string;
    ends_at: string;
    duration_minutes: number;
    amount: string;
    currency: string;
  };
};

export type ClassRecording = { id: number; saved_at: string };

export type LiveClassBookingStatus = {
  booking_reference: string;
  status: string;
  programme: string;
  subject: string;
  level: string;
  topic: string;
  tutor: string;
  starts_at: string;
  ends_at: string;
  duration_minutes: number;
  amount: string;
  currency: string;
  invoice_number: string | null;
  invoice_ready: boolean;
  zoom_join_url: string;
  payment_resumable_until?: string | null;
  payment_processing?: boolean;
  payment_failed?: boolean;
  refunded_amount?: string | null;
  programme_code?: string;
  subject_code?: string;
  tutor_accepted?: boolean;
  tutor_answer_due?: string | null;
  tutor_unanswered?: boolean;
  decline_reason?: string;
  will_be_recorded?: boolean;
  recordings?: ClassRecording[];
};

export type BookableTutor = { id: number; name: string };

export type LiveClassRequestInput = {
  tutor_id: number | null;
  programme: string;
  subject: string;
  level: string;
  topic: string;
  starts_at: string;
  duration_hours: number;
  idempotency_key: string;
  recording_agreed: boolean;
};

export type LiveClassRequestResult =
  | { reference: string }
  | { error: string; suggestedTimes: string[]; freeTutors: BookableTutor[] };

export type VideoRequestCheckoutSession = {
  request_reference: string;
  status: string;
  gateway_url: string;
  fields: Record<string, string>;
  request: {
    request_type: string;
    programme: string;
    subject: string;
    level: string;
    topic: string;
    preferred_duration_minutes: number;
    amount: string;
    currency: string;
  };
};

export type StudentVideoRequest = {
  request_reference: string;
  ticket_number: string | null;
  status: string;
  status_label: string;
  request_type: string;
  request_type_label: string;
  programme: string;
  subject: string;
  level: string;
  topic: string;
  preferred_duration_minutes: number;
  amount: string;
  currency: string;
  tutor: string;
  requests_ahead: number | null;
  queue_position: number | null;
  estimated_ready_from: string | null;
  estimated_ready_to: string | null;
  invoice_number: string | null;
  invoice_ready: boolean;
  document_count: number;
  payment_resumable_until?: string | null;
  payment_processing?: boolean;
  payment_failed?: boolean;
  refunded_amount?: string | null;
  video: null | {
    provider: "youtube" | "direct" | "vimeo" | "s3";
    youtube_video_id: string;
    direct_download_url: string;
    playback_url?: string;
  };
};

export type ProtectedLesson = {
  course_slug: string;
  course_title: string;
  // Missing only while the website runs ahead of the backend during a release.
  lessons?: { slug: string; title: string; duration_minutes: number; module_title: string }[];
  files?: { id: number; title: string; type: string }[];
  lesson: {
    id: number;
    slug: string;
    title: string;
    summary: string;
    lesson_body: string;
    duration_minutes: number;
    module: string;
    video: null | {
      provider: string;
      youtube_video_id: string;
      playback_url?: string;
      duration_seconds: number;
    };
  };
  resume: ResumeState;
};

function cmsBaseUrl(): string {
  const workerBindings = env as unknown as { CMS_API_URL?: string };
  const base = (workerBindings.CMS_API_URL || process.env.CMS_API_URL)?.replace(/\/$/, "");
  if (!base) throw new Error("The protected student API is not configured.");
  return normalizeCmsApiBaseUrl(base);
}

// React's request-local cache deduplicates token verification for the
// courses, orders and video-request reads. It does not cache HTTP responses
// or share credentials between users or requests.
const accessToken = cache(async function accessToken(): Promise<string> {
  await requireVerifiedAccount();
  const token = await getVerifiedStudentAccessToken();
  if (!token) throw new Error("Your student session has expired. Please log in again.");
  return token;
});

async function studentFetch<T>(path: string, init: RequestInit = {}): Promise<T> {
  const token = await accessToken();
  const response = await fetch(`${cmsBaseUrl()}${path}`, {
    ...init,
    headers: {
      Accept: "application/json",
      Authorization: `Bearer ${token}`,
      ...(init.body ? { "Content-Type": "application/json" } : {}),
      ...(init.headers ?? {}),
    },
    cache: "no-store",
    signal: AbortSignal.timeout(8_000),
  });
  if (!response.ok) {
    const body = await response.text();
    throw new Error(`Student API request failed (${response.status}): ${body.slice(0, 180)}`);
  }
  return response.json() as Promise<T>;
}

/** What the student API can answer together: READS in backend/content/student_reads.py. */
type ReadName =
  | "courses" | "curriculum" | "live-classes/bookings" | "new-year" | "notifications" | "number"
  | "orders" | "parent" | "school" | "school-sharing" | "video-requests";

// Every request to the student API checks the student again, so the parts of one page ask together.
// The reader belongs to one page request; nothing is shared between requests or students.
const reader = cache(() => readTogether<ReadName>(accessToken, (names) =>
  studentFetch(`/student/reads/?${new URLSearchParams({ names: names.join(",") })}`, { redirect: "manual" })));

function studentRead<T>(name: ReadName): Promise<T> {
  return reader()<T>(name);
}

export const getStudentCurriculum = cache(async (): Promise<StudentCurriculum | null> => {
  const payload = await studentRead<{ curriculum?: unknown; academic_level?: unknown }>("curriculum");
  if (payload.curriculum === "" && payload.academic_level === "") return null;
  const scope = studentCurriculum(payload.curriculum, payload.academic_level);
  if (!scope) throw new Error("The saved learning profile could not be verified.");
  return scope;
});

/** The question asked once in each new school year. There are no choices when nothing has to be answered. */
export type NewYear = { school_year: number; academic_level: string; choices: string[] };

export const getNewYear = cache(async (): Promise<NewYear> =>
  studentRead<NewYear>("new-year"));

export async function answerNewYear(academicLevel: string): Promise<void> {
  await studentFetch("/student/new-year/", {
    method: "POST", redirect: "manual", body: JSON.stringify({ academic_level: academicLevel }),
  });
}

export type StudentSchool = { name: string; code: string; place: string };

export async function getStudentSchool(): Promise<StudentSchool> {
  return studentRead<StudentSchool>("school");
}

export async function saveStudentSchool(name: string, code: string): Promise<void> {
  await studentFetch("/student/school/", { method: "POST", redirect: "manual", body: JSON.stringify({ name, code }) });
}

/** A school that added this student, or that the student joined. It sees progress only while the student agrees. */
export type SchoolSharing = { id: number; school: string; place: string; status: "waiting" | "agreed" | "stopped" };

export const getSchoolSharing = cache(async (): Promise<SchoolSharing[]> =>
  studentRead<SchoolSharing[]>("school-sharing"));

export async function answerSchool(answer: { id: number; agrees: boolean } | { code: string; agrees: true }): Promise<void> {
  await studentFetch("/student/school-sharing/", { method: "POST", redirect: "manual", body: JSON.stringify(answer) });
}

/** The school a code belongs to, or null when the code does not work. */
export async function schoolForCode(code: string): Promise<{ school: string; place: string } | null> {
  try {
    return await studentFetch(`/student/school-code/?${new URLSearchParams({ code })}`, { redirect: "manual" });
  } catch (error) {
    if (error instanceof Error && error.message.includes("(404)")) return null;
    throw error;
  }
}

/** The unique number the academy gave this student when they registered. */
export const getStudentNumber = cache(async (): Promise<string | null> => {
  const payload = await registeredAs();
  return typeof payload.student_number === "string" ? payload.student_number : null;
});

/** What a school teacher in training teaches: the school, the grades as "caps:Grade 10", and the subjects. */
export type Teaching = { school: string; grades: string[]; subjects: string[] };

const registeredAs = cache(() => studentRead<{ student_number?: unknown; is_teacher?: unknown; teaching?: Teaching | null }>("number"));

/** A school teacher in training uses the same pages as a student. Only words and the choice of grade differ. */
export const isSchoolTeacher = cache(async (): Promise<boolean> =>
  registeredAs().then(payload => payload.is_teacher === true, () => false));

/** Null for a student. */
export const getTeaching = cache(async (): Promise<Teaching | null> =>
  registeredAs().then(payload => payload.is_teacher === true ? payload.teaching ?? { school: "", grades: [], subjects: [] } : null, () => null));

export async function saveTeaching(grades: string[], subjects: string[]): Promise<void> {
  await studentFetch("/student/teaching/", { method: "POST", redirect: "manual", body: JSON.stringify({ grades, subjects }) });
}

/** Who gets this student's progress reports. */
export type StudentParent = {
  is_adult: boolean | null;
  status: "none" | "waiting" | "confirmed" | "stopped";
  name: string;
  email: string;
  can_change: boolean;
};

export async function getStudentParent(): Promise<StudentParent> {
  return studentRead<StudentParent>("parent");
}

/** Save or remove the parent. Returns a sentence for the student when the academy does not allow it. */
export async function changeStudentParent(parent: { name: string; email: string } | null): Promise<string | null> {
  const token = await accessToken();
  const response = await fetch(`${cmsBaseUrl()}/student/parent/`, {
    method: parent ? "PUT" : "DELETE",
    headers: { Accept: "application/json", Authorization: `Bearer ${token}`, ...(parent ? { "Content-Type": "application/json" } : {}) },
    ...(parent ? { body: JSON.stringify(parent) } : {}),
    cache: "no-store",
    signal: AbortSignal.timeout(8_000),
  });
  if (response.ok) return null;
  const body = (await response.json().catch(() => ({}))) as { detail?: unknown };
  return response.status === 409 && typeof body.detail === "string"
    ? body.detail
    : "Your change could not be saved. Check the details and try again.";
}

export async function saveStudentCurriculum(scope: StudentCurriculum): Promise<void> {
  await studentFetch("/student/curriculum/", {
    method: "POST",
    redirect: "manual",
    body: JSON.stringify(scope),
  });
}

async function checkoutKey(courseSlug: string): Promise<string> {
  const student = await requireVerifiedAccount();
  const bytes = new TextEncoder().encode(`${student.id}:${courseSlug}`);
  const digest = await crypto.subtle.digest("SHA-256", bytes);
  return `checkout-${Array.from(new Uint8Array(digest)).slice(0, 20).map((value) => value.toString(16).padStart(2, "0")).join("")}`;
}

export async function getStudentPaymentStatus(reference: string): Promise<StudentPaymentStatus> {
  return studentFetch<StudentPaymentStatus>(`/student/payments/${encodeURIComponent(reference)}/`);
}

export async function createStudentCheckout(courseSlug: string): Promise<CheckoutSession> {
  return studentFetch<CheckoutSession>("/student/checkout/", {
    method: "POST",
    body: JSON.stringify({
      course_slug: courseSlug,
      idempotency_key: await checkoutKey(courseSlug),
    }),
  });
}

async function liveClassCheckoutKey(slotId: string, topic: string, attempt: string): Promise<string> {
  const student = await requireVerifiedAccount();
  const normalizedTopic = topic.trim().replace(/\s+/g, " ").toLowerCase();
  const bytes = new TextEncoder().encode(`${student.id}:${slotId}:${normalizedTopic}:${attempt}`);
  const digest = await crypto.subtle.digest("SHA-256", bytes);
  const hex = Array.from(new Uint8Array(digest))
    .slice(0, 20)
    .map((value) => value.toString(16).padStart(2, "0"))
    .join("");
  return `liveclass-${hex}`;
}

async function liveClassOptions(): Promise<{ recording_enabled?: boolean }> {
  return studentFetch("/student/live-classes/checkout/");
}

/** Whether live classes are recorded, so the student has to agree before booking. */
export async function liveClassesAreRecorded(): Promise<boolean> {
  return (await liveClassOptions()).recording_enabled === true;
}

export async function createStudentLiveClassCheckout(
  slotId: string,
  topic: string,
  attempt: string,
  recordingAgreed = false,
): Promise<LiveClassCheckoutSession> {
  return studentFetch<LiveClassCheckoutSession>("/student/live-classes/checkout/", {
    method: "POST",
    body: JSON.stringify({
      slot_id: slotId,
      topic: topic.trim(),
      recording_agreed: recordingAgreed,
      idempotency_key: await liveClassCheckoutKey(slotId, topic, attempt),
    }),
  });
}

/** Reopen the student's own unpaid booking while its tutor slot is still held. */
export async function resumeStudentLiveClassCheckout(reference: string): Promise<LiveClassCheckoutSession> {
  return studentFetch<LiveClassCheckoutSession>(
    `/student/live-classes/bookings/${encodeURIComponent(reference)}/checkout/`,
    { method: "POST" },
  );
}

/** Every active tutor. Students may ask any of them for any time. */
export async function getBookableTutors(): Promise<BookableTutor[]> {
  return studentFetch<BookableTutor[]>("/student/live-classes/requests/");
}

/** Ask a tutor for a time. A clash comes back with free times and free tutors to choose from. */
export async function requestLiveClass(input: LiveClassRequestInput): Promise<LiveClassRequestResult> {
  const token = await accessToken();
  const response = await fetch(`${cmsBaseUrl()}/student/live-classes/requests/`, {
    method: "POST",
    headers: { Accept: "application/json", "Content-Type": "application/json", Authorization: `Bearer ${token}` },
    body: JSON.stringify(input),
    cache: "no-store",
    signal: AbortSignal.timeout(12_000),
  });
  const body = (await response.json().catch(() => ({}))) as {
    booking_reference?: string; detail?: unknown; suggested_times?: string[]; free_tutors?: BookableTutor[];
  };
  if (response.ok && body.booking_reference) return { reference: body.booking_reference };
  const known = (response.status === 400 || response.status === 409) && typeof body.detail === "string";
  return {
    error: known ? String(body.detail) : "Your booking could not be sent. Check the details and try again.",
    suggestedTimes: body.suggested_times ?? [],
    freeTutors: body.free_tutors ?? [],
  };
}

export async function getStudentLiveClassBooking(
  reference: string,
): Promise<LiveClassBookingStatus> {
  return studentFetch<LiveClassBookingStatus>(
    `/student/live-classes/bookings/${encodeURIComponent(reference)}/`,
  );
}

export type StudentUpcomingClass = {
  reference: string;
  status: string;
  topic: string;
  level: string;
  tutor: string;
  starts_at: string;
  ends_at: string;
  zoom_join_url: string;
};

export async function getStudentUpcomingClasses(): Promise<StudentUpcomingClass[]> {
  if (__E2E_SYNTHETIC_STUDENT__) return [];
  return studentRead<StudentUpcomingClass[]>("live-classes/bookings");
}

export async function createStudentVideoRequestCheckout(
  formData: FormData,
): Promise<VideoRequestCheckoutSession> {
  const token = await accessToken();
  const response = await fetch(`${cmsBaseUrl()}/student/video-requests/checkout/`, {
    method: "POST",
    headers: {
      Accept: "application/json",
      Authorization: `Bearer ${token}`,
    },
    body: formData,
    cache: "no-store",
    signal: AbortSignal.timeout(30_000),
  });
  if (!response.ok) {
    const body = await response.text();
    throw new Error(`Video request failed (${response.status}): ${body.slice(0, 240)}`);
  }
  return response.json() as Promise<VideoRequestCheckoutSession>;
}

/** Reopen the student's own unpaid video request, with the details and documents already sent. */
export async function resumeStudentVideoRequestCheckout(reference: string): Promise<VideoRequestCheckoutSession> {
  return studentFetch<VideoRequestCheckoutSession>(
    `/student/video-requests/${encodeURIComponent(reference)}/checkout/`,
    { method: "POST" },
  );
}

export async function getStudentVideoRequests(): Promise<StudentVideoRequest[]> {
  if (__E2E_SYNTHETIC_STUDENT__) return [];
  return studentRead<StudentVideoRequest[]>("video-requests");
}

export async function getStudentVideoRequest(reference: string): Promise<StudentVideoRequest> {
  return studentFetch<StudentVideoRequest>(
    `/student/video-requests/${encodeURIComponent(reference)}/`,
  );
}

// Django REST Framework answers 406 before running the view unless one of its own
// renderers (JSON) is acceptable, even though these views stream a file.
const PDF_ACCEPT = "application/pdf, application/json";

export async function downloadStudentVideoRequestInvoice(reference: string): Promise<Response> {
  const token = await accessToken();
  return fetch(
    `${cmsBaseUrl()}/student/video-requests/${encodeURIComponent(reference)}/invoice/`,
    {
      headers: { Accept: PDF_ACCEPT, Authorization: `Bearer ${token}` },
      cache: "no-store",
      signal: AbortSignal.timeout(8_000),
    },
  );
}

export async function streamStudentRequestedVideo(reference: string): Promise<Response> {
  const token = await accessToken();
  // Limit only the wait for headers. The body streams for as long as the video plays.
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), 30_000);
  try {
    return await fetch(
      `${cmsBaseUrl()}/student/video-requests/${encodeURIComponent(reference)}/video/`,
      {
        headers: { Accept: "video/mp4, application/json", Authorization: `Bearer ${token}` },
        cache: "no-store",
        signal: controller.signal,
      },
    );
  } finally {
    clearTimeout(timer);
  }
}

export async function openStudentClassRecording(path: string): Promise<{ url: string }> {
  return studentFetch<{ url: string }>(path);
}

export async function downloadStudentLiveClassInvoice(reference: string): Promise<Response> {
  const token = await accessToken();
  return fetch(
    `${cmsBaseUrl()}/student/live-classes/bookings/${encodeURIComponent(reference)}/invoice/`,
    {
      headers: { Accept: PDF_ACCEPT, Authorization: `Bearer ${token}` },
      cache: "no-store",
      signal: AbortSignal.timeout(8_000),
    },
  );
}

export async function downloadStudentCourseInvoice(reference: string): Promise<Response> {
  const token = await accessToken();
  return fetch(
    `${cmsBaseUrl()}/student/orders/${encodeURIComponent(reference)}/invoice/`,
    {
      headers: { Accept: PDF_ACCEPT, Authorization: `Bearer ${token}` },
      cache: "no-store",
      signal: AbortSignal.timeout(8_000),
    },
  );
}

export async function getStudentCourses(): Promise<StudentCourse[]> {
  if (__E2E_SYNTHETIC_STUDENT__) return __E2E_SYNTHETIC_WORKFLOWS__ ? visualTestCourses : [];
  return studentRead<StudentCourse[]>("courses");
}

export async function getStudentOrders(): Promise<StudentOrder[]> {
  if (__E2E_SYNTHETIC_STUDENT__) return __E2E_SYNTHETIC_WORKFLOWS__ ? visualTestOrders : [];
  return studentRead<StudentOrder[]>("orders");
}

export async function getStudentNotifications(): Promise<StudentNotification[]> {
  if (__E2E_SYNTHETIC_STUDENT__) return [];
  return studentRead<StudentNotification[]>("notifications");
}

export async function getProtectedLesson(courseSlug: string, lessonSlug: string): Promise<ProtectedLesson> {
  return studentFetch<ProtectedLesson>(
    `/student/lessons/${encodeURIComponent(courseSlug)}/${encodeURIComponent(lessonSlug)}/`,
  );
}

export async function saveStudentProgress(input: {
  courseSlug: string;
  lessonSlug: string;
  positionSeconds: number;
  progressPercent?: number;
}): Promise<ResumeState> {
  return studentFetch<ResumeState>("/student/progress/", {
    method: "PATCH",
    body: JSON.stringify({
      course_slug: input.courseSlug,
      lesson_slug: input.lessonSlug,
      position_seconds: input.positionSeconds,
      ...(typeof input.progressPercent === "number" ? { progress_percent: input.progressPercent } : {}),
    }),
  });
}

export function getStudentHomework(reference: string): Promise<{
  assigned: boolean;
  submitted: boolean;
  filename: string;
  attendance?: string;
  score?: number | null;
  homework?: string;
}> {
  return studentFetch(`/student/live-classes/bookings/${encodeURIComponent(reference)}/homework/`);
}

export async function requestStudentMathTutor(action: "access" | "solve" | "narration" | "generation", body?: Blob, contentType?: string) {
  if (__E2E_SYNTHETIC_STUDENT__ && action === "access") {
    return Response.json({ eligible: true, activities: true, narration: true, videos_limit: 5, videos_remaining: 5, videos_reset_at: "2100-01-01T00:00:00+02:00" });
  }
  const token = await accessToken();
  const endpoint = action === "narration" || action === "generation" ? `/student/math-tutor/${action}/` : "/student/math-tutor/";
  return fetchPrivateUpstream(`${cmsBaseUrl()}${endpoint}`, {
    method: action === "access" ? "GET" : "POST",
    headers: {
      Authorization: `Bearer ${token}`,
      Accept: action === "narration" ? "audio/wav, audio/mpeg, application/json" : "application/json",
      ...(contentType ? { "Content-Type": contentType } : {}),
    },
    body,
    cache: "no-store",
    // A solve can wait for Claude (45 s) and then for the backup model (38 s).
    signal: AbortSignal.timeout(action === "access" ? 4_000 : action === "solve" ? 90_000 : 52_000),
  });
}

export async function requestStudentMathVault(path: string, method: "GET" | "POST" | "PUT", options: { body?: Blob; contentType?: string; range?: string; signal?: AbortSignal; token?: string } = {}) {
  const token = options.token ?? await accessToken();
  return fetchPrivateUpstream(`${cmsBaseUrl()}/student/math-tutor/vault/${path}`, {
    method,
    headers: {
      Authorization: `Bearer ${token}`,
      ...(options.contentType ? { "Content-Type": options.contentType } : {}),
      ...(options.range ? { Range: options.range } : {}),
    },
    body: options.body,
    cache: "no-store",
    // Do not cut off a legitimate long-lived video stream after a wall-clock timeout.
    signal: method === "GET" && path.endsWith("/watch/") ? options.signal : AbortSignal.timeout(39_000),
  });
}

export async function requestStudentMathActivity(path: string, method: "GET" | "POST", body: Blob | undefined, token: string) {
  return fetchPrivateUpstream(cmsBaseUrl() + "/student/math-tutor/activities/" + (path ? path + "/" : ""), {
    method, headers: { Authorization: "Bearer " + token, ...(body ? { "Content-Type": "application/json" } : {}) },
    body, cache: "no-store", signal: AbortSignal.timeout(90_000),
  });
}

export async function requestStudentMathTopic(path: string, method: "GET" | "POST", body: Blob | undefined, token: string) {
  return fetchPrivateUpstream(cmsBaseUrl() + "/student/math-tutor/topics/" + (path ? path + "/" : ""), {
    method, headers: { Authorization: "Bearer " + token, ...(body ? { "Content-Type": "application/json" } : {}) },
    body, cache: "no-store", signal: AbortSignal.timeout(90_000),
  });
}

export async function requestExamPreparations(query: string, token: string) {
  return fetchPrivateUpstream(cmsBaseUrl() + "/student/exam-preparations/?" + query, {
    method: "GET", headers: { Authorization: "Bearer " + token, Accept: "application/json" },
    cache: "no-store", signal: AbortSignal.timeout(45_000),
  });
}
