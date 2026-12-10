import type { LiveClassSlot } from "@/lib/live-classes";
import { cache } from "react";
import { env } from "cloudflare:workers";
import { normalizeCmsApiBaseUrl } from "@/lib/cms-api-url";
import { createSupabaseServerClient } from "@/lib/supabase/server";
import { requireVerifiedStudent } from "@/lib/auth";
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

export type CheckoutSession = {
  payment_reference: string;
  status: string;
  gateway_url: string;
  fields: Record<string, string>;
  course: { slug: string; title: string };
};

export type LiveClassPaymentProvider = "payfast" | "paystack";

export type LiveClassCheckoutSession = {
  booking_reference: string;
  status: string;
  gateway_url: string;
  payment_provider?: LiveClassPaymentProvider;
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
  reschedule_requests_enabled?: boolean;
};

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
  video: null | {
    provider: "youtube" | "direct";
    youtube_video_id: string;
    direct_download_url: string;
  };
};

export type ProtectedLesson = {
  course_slug: string;
  course_title: string;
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
  await requireVerifiedStudent();
  const supabase = await createSupabaseServerClient();
  const { data, error } = await supabase.auth.getSession();
  const token = data.session?.access_token;
  if (error || !token) throw new Error("Your student session has expired. Please log in again.");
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

export async function getVerifiedLiveClassSlots(filters: {
  programme: string;
  subject: string;
}): Promise<{ slots: LiveClassSlot[]; unavailable: boolean }> {
  const query = new URLSearchParams(filters);
  try {
    // This page has already verified the student. Use the authenticated,
    // no-store API path, not the public catalogue's shared address quota.
    const slots = await studentFetch<unknown>(`/live-classes/slots/?${query}`);
    return Array.isArray(slots)
      ? { slots: slots as LiveClassSlot[], unavailable: false }
      : { slots: [], unavailable: true };
  } catch {
    return { slots: [], unavailable: true };
  }
}

export class StudentCheckoutConflict extends Error {
  constructor(public readonly code: string, public readonly reference: string) {
    super("This course payment already exists.");
  }
}

async function checkoutKey(courseSlug: string, attempt: string): Promise<string> {
  const student = await requireVerifiedStudent();
  const bytes = new TextEncoder().encode(`${student.id}:${courseSlug}:${attempt}`);
  const digest = await crypto.subtle.digest("SHA-256", bytes);
  return `checkout-${Array.from(new Uint8Array(digest)).slice(0, 20).map((value) => value.toString(16).padStart(2, "0")).join("")}`;
}

export async function createStudentCheckout(courseSlug: string, attempt: string): Promise<CheckoutSession> {
  const token = await accessToken();
  const response = await fetch(`${cmsBaseUrl()}/student/checkout/`, {
    method: "POST",
    headers: { Accept: "application/json", "Content-Type": "application/json", Authorization: `Bearer ${token}` },
    body: JSON.stringify({ course_slug: courseSlug, idempotency_key: await checkoutKey(courseSlug, attempt) }),
    redirect: "error",
    cache: "no-store",
    signal: AbortSignal.timeout(8_000),
  });
  if (response.status === 409) {
    const state = await response.json() as { code?: unknown; payment_reference?: unknown };
    if (typeof state.code === "string" && typeof state.payment_reference === "string"
        && /^PF-[A-Za-z0-9_-]{8,64}$/.test(state.payment_reference)) {
      throw new StudentCheckoutConflict(state.code, state.payment_reference);
    }
  }
  if (!response.ok) throw new Error("The course checkout could not be prepared.");
  return response.json() as Promise<CheckoutSession>;
}

async function liveClassCheckoutKey(slotId: string, topic: string, attempt: string): Promise<string> {
  const student = await requireVerifiedStudent();
  const normalizedTopic = topic.trim().replace(/\s+/g, " ").toLowerCase();
  const bytes = new TextEncoder().encode(`${student.id}:${slotId}:${normalizedTopic}:${attempt}`);
  const digest = await crypto.subtle.digest("SHA-256", bytes);
  const hex = Array.from(new Uint8Array(digest))
    .slice(0, 20)
    .map((value) => value.toString(16).padStart(2, "0"))
    .join("");
  return `liveclass-${hex}`;
}

export async function supportsPaystackLiveClassCheckout(): Promise<boolean> {
  try {
    const options = await studentFetch<{ paystack_enabled?: boolean }>("/student/live-classes/checkout/");
    return options.paystack_enabled === true;
  } catch {
    // Older AWS backend revisions and a disabled provider retain PayFast checkout.
    return false;
  }
}

export async function createStudentLiveClassCheckout(
  slotId: string,
  topic: string,
  attempt: string,
  paymentProvider: LiveClassPaymentProvider = "payfast",
): Promise<LiveClassCheckoutSession> {
  return studentFetch<LiveClassCheckoutSession>("/student/live-classes/checkout/", {
    method: "POST",
    body: JSON.stringify({
      slot_id: slotId,
      topic: topic.trim(),
      payment_provider: paymentProvider,
      idempotency_key: await liveClassCheckoutKey(slotId, topic, attempt),
    }),
  });
}

export async function getStudentLiveClassBooking(
  reference: string,
): Promise<LiveClassBookingStatus> {
  return studentFetch<LiveClassBookingStatus>(
    `/student/live-classes/bookings/${encodeURIComponent(reference)}/`,
  );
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

export async function getStudentVideoRequests(): Promise<StudentVideoRequest[]> {
  if (__E2E_SYNTHETIC_STUDENT__) return [];
  return studentFetch<StudentVideoRequest[]>("/student/video-requests/");
}

export async function getStudentVideoRequest(reference: string): Promise<StudentVideoRequest> {
  return studentFetch<StudentVideoRequest>(
    `/student/video-requests/${encodeURIComponent(reference)}/`,
  );
}

// Django negotiates JSON errors before returning the PDF FileResponse. Keep
// Accept broad on attachment requests so a protected PDF can reach the browser.
const invoiceAccept = "*/*";

export async function downloadStudentVideoRequestInvoice(reference: string): Promise<Response> {
  const token = await accessToken();
  return fetch(
    `${cmsBaseUrl()}/student/video-requests/${encodeURIComponent(reference)}/invoice/`,
    {
      headers: { Accept: invoiceAccept, Authorization: `Bearer ${token}` },
      cache: "no-store",
      signal: AbortSignal.timeout(8_000),
    },
  );
}

export async function streamStudentRequestedVideo(reference: string): Promise<Response> {
  const token = await accessToken();
  return fetch(
    `${cmsBaseUrl()}/student/video-requests/${encodeURIComponent(reference)}/video/`,
    {
      // DRF negotiates the request before Django can return its authenticated video FileResponse.
      headers: { Accept: "*/*", Authorization: `Bearer ${token}` },
      cache: "no-store",
      signal: AbortSignal.timeout(30_000),
    },
  );
}

export async function downloadStudentLiveClassInvoice(reference: string): Promise<Response> {
  const token = await accessToken();
  return fetch(
    `${cmsBaseUrl()}/student/live-classes/bookings/${encodeURIComponent(reference)}/invoice/`,
    {
      headers: { Accept: invoiceAccept, Authorization: `Bearer ${token}` },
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
      headers: { Accept: invoiceAccept, Authorization: `Bearer ${token}` },
      cache: "no-store",
      signal: AbortSignal.timeout(8_000),
    },
  );
}

export async function getStudentCourses(): Promise<StudentCourse[]> {
  if (__E2E_SYNTHETIC_STUDENT__) return __E2E_SYNTHETIC_WORKFLOWS__ ? visualTestCourses : [];
  return studentFetch<StudentCourse[]>("/student/courses/");
}

export async function getStudentOrders(): Promise<StudentOrder[]> {
  if (__E2E_SYNTHETIC_STUDENT__) return __E2E_SYNTHETIC_WORKFLOWS__ ? visualTestOrders : [];
  return studentFetch<StudentOrder[]>("/student/orders/");
}

export async function getStudentNotifications(): Promise<StudentNotification[]> {
  if (__E2E_SYNTHETIC_STUDENT__) return [];
  return studentFetch<StudentNotification[]>("/student/notifications/");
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

export function getStudentHomework(reference: string): Promise<{assigned: boolean; submitted: boolean; filename: string}> {
  return studentFetch(`/student/live-classes/bookings/${encodeURIComponent(reference)}/homework/`);
}


export type StudentRescheduleState = {
  booking_reference: string;
  current_slot_id: number;
  eligible: boolean;
  pending: null | { id: number; status: "pending_provider_verification" | "review_window_closed"; starts_at: string; ends_at: string };
  options: { id: number; starts_at: string; ends_at: string }[];
};

export async function getStudentRescheduleState(reference: string): Promise<StudentRescheduleState> {
  return studentFetch<StudentRescheduleState>(
    `/student/live-classes/bookings/${encodeURIComponent(reference)}/reschedule/`,
  );
}
