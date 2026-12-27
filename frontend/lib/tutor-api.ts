import "server-only";
import { cache } from "react";

import { env } from "cloudflare:workers";
import { normalizeCmsApiBaseUrl } from "@/lib/cms-api-url";
import { getVerifiedStudentAccessToken } from "@/lib/auth";

export type TutorSlot = {
  id: number;
  programme: "caps" | "ieb" | "tvet" | "university";
  subject: "mathematics" | "mathematical_literacy";
  level: string;
  starts_at: string;
  ends_at: string;
  duration_hours: number;
  zoom_join_url: string;
  is_active: boolean;
  price: string;
  reserved: boolean;
  editable: boolean;
};

export type TutorAcademicRecord = {
  attendance: "" | "attended" | "missed" | "excused";
  homework: "" | "assigned" | "submitted";
  score: number | null;
};

export type TutorAcademicMetrics = {
  average_score: number | null; assessed: number; attended: number; missed: number;
  excused: number; attendance_rate: number | null; homework_assigned: number;
  homework_submitted: number; homework_completion: number | null;
};

export type TutorAcademicActivity = {
  totals: TutorAcademicMetrics & { eligible_bookings: number; score_change: number | null };
  weekly: (TutorAcademicMetrics & { week: string })[];
  topics: { topic: string; average_score: number | null; assessed: number }[];
  missed_weekdays: { day: number; missed: number }[];
  individual_progress: { student: string; weekly: { week: string; average_score: number | null }[] }[];
  students: { student: string; course: string; sessions: number; average_score: number | null; change: number | null }[];
  student_rows: number;
};

export type TutorBooking = {
  reference: string;
  status: string;
  topic: string;
  programme: string;
  subject: string;
  level: string;
  starts_at: string;
  ends_at: string;
  duration_hours: number;
  amount: string;
  student_name: string;
  student_email: string;
  zoom_join_url: string;
  zoom_link_editable?: boolean;
  academic_editable?: boolean;
  academic_record?: TutorAcademicRecord | null;
  homework_uploaded?: boolean;
  zoom_joined_at?: string | null;
  answer_due?: string | null;
  student_first_name?: string;
  school_teacher?: boolean;
  teacher_note?: string;
  decline_reason?: string;
  recordings?: { id: number; saved_at: string }[];
  recording_upload?: boolean;
};

export type TutorHistoryMonth = {
  month: string;
  slots: number;
  bookings: number;
  completed_bookings: number;
  completed_sessions: number;
  scheduled_teaching_hours: number;
  earnings: string;
};

export type TutorHistory = {
  currency: "ZAR";
  timezone: string;
  totals: Omit<TutorHistoryMonth, "month"> & { students: number };
  monthly: TutorHistoryMonth[];
};

export type TutorTeachingActivity = {
  start: string;
  as_of: string;
  sessions: number;
  active_students: number;
  hours: number;
  weekly: { week: string; sessions: number; hours: number }[];
  topics: { topic: string; sessions: number; hours: number }[];
  students: { student: string; course: string; sessions: number }[];
  student_rows: number;
};

export type TutorDashboard = {
  tutor: { name: string; email: string; number?: string | null };
  rate_per_hour: string;
  max_hours: number;
  slots: TutorSlot[];
  bookings: TutorBooking[];
  recording_enabled?: boolean;
  summary: { upcoming_slots: number; confirmed_classes: number };
  analytics?: TutorHistory;
  teaching_activity?: TutorTeachingActivity;
  academic_activity?: TutorAcademicActivity;
};

export class TutorApiError extends Error {
  constructor(public readonly status: number, message: string) {
    super(message);
    this.name = "TutorApiError";
  }
}

// Cache only the tutor's verified token within one React server request.
// Django enforces tutor ownership on every subsequent no-store API request.
const verifiedTutorToken = cache(async () => {
  // Reuse the request-local authoritative Auth lookup. This provides identity,
  // not a tutor role; Django verifies approval on every no-store request.
  const token = await getVerifiedStudentAccessToken();
  if (!token) throw new TutorApiError(401, "Sign in with a verified tutor account.");
  return token;
});

export async function tutorFetch<T>(
  path: string,
  method: "GET" | "POST" | "PATCH" | "DELETE" = "GET",
  data?: Record<string, unknown>,
): Promise<T> {
  const token = await verifiedTutorToken();

  const bindings = env as unknown as { CMS_API_URL?: string };
  const configured = bindings.CMS_API_URL || process.env.CMS_API_URL;
  if (!configured) throw new TutorApiError(503, "Tutor services are temporarily unavailable.");
  const base = normalizeCmsApiBaseUrl(configured);
  let response: Response;
  try {
    response = await fetch(`${base}${path}`, {
      method,
      headers: {
        Accept: "application/json",
        Authorization: `Bearer ${token}`,
        ...(data ? { "Content-Type": "application/json" } : {}),
      },
      ...(data ? { body: JSON.stringify(data) } : {}),
      cache: "no-store",
      signal: AbortSignal.timeout(12_000),
    });
  } catch {
    throw new TutorApiError(503, "Tutor services are temporarily unavailable.");
  }
  if (!response.ok) {
    let message = response.status === 401 || response.status === 403
      ? "This account has not been approved as a tutor."
      : path.startsWith("/tutor/videos/")
        ? "The video upload is temporarily unavailable. Try again."
        : "Unable to save your tutor session. Check the details and try again.";
    if (response.status === 400) {
      const body = (await response.json().catch(() => ({}))) as { detail?: unknown; zoom_join_url?: unknown };
      const problem = Array.isArray(body.zoom_join_url) ? body.zoom_join_url[0] : body.detail;
      if (typeof problem === "string") message = problem.slice(0, 250);
    }
    throw new TutorApiError(response.status, message);
  }
  return response.json() as Promise<T>;
}

export function getTutorDashboard(): Promise<TutorDashboard> {
  return tutorFetch<TutorDashboard>("/tutor/dashboard/");
}

export type TutorPaymentHistory = {
  payments: { reference: string; amount: string; service: string; settled_at: string }[];
  page: number;
  total_pages: number;
};

export type TutorEarnings = {
  currency: "ZAR";
  categories: Record<"course" | "live_class" | "video", {
    count: number; students: number; gross: string; earned: string;
  }>;
  unique_students: number;
  total: string;
  paid_out: string;
  outstanding: string;
  classes_attended: number;
  bank_account_mask: string;
  recipient_verified: boolean;
  payment_history?: TutorPaymentHistory;
};

export function getTutorEarnings(paymentPage?: string): Promise<TutorEarnings> {
  const query = paymentPage && /^[0-9]{1,6}$/.test(paymentPage) ? `?payments_page=${paymentPage}` : "";
  return tutorFetch<TutorEarnings>(`/tutor/earnings/${query}`);
}

export type TutorMonthlyReport = {
  id: number; month: string; reference: string;
  earned: string; paid: string; closing: string; emailed_at: string | null;
};

export function getTutorMonthlyReports(): Promise<TutorMonthlyReport[]> {
  return tutorFetch<TutorMonthlyReport[]>("/tutor/reports/");
}

export type SlotInput = {
  programme?: string;
  subject?: string;
  level?: string;
  starts_at?: string;
  duration_hours?: number;
  zoom_join_url?: string;
  is_active?: boolean;
};

export function createTutorSlot(input: SlotInput): Promise<TutorSlot> {
  return tutorFetch<TutorSlot>("/tutor/slots/", "POST", input);
}

export function updateTutorSlot(id: number, input: SlotInput): Promise<TutorSlot> {
  return tutorFetch<TutorSlot>(`/tutor/slots/${id}/`, "PATCH", input);
}

export function answerTutorBooking(
  reference: string, answer: { accept: true; zoom_join_url: string } | { accept: false; reason: string },
): Promise<{ status: string }> {
  return tutorFetch(`/tutor/bookings/${encodeURIComponent(reference)}/answer/`, "POST", answer);
}

export function changeTutorZoomLink(reference: string, zoom_join_url: string): Promise<{ zoom_join_url: string }> {
  return tutorFetch(`/tutor/bookings/${encodeURIComponent(reference)}/zoom-link/`, "PATCH", { zoom_join_url });
}

export type TutorVideo = { id: string; title: string; provider: "s3" | "vimeo"; ready: boolean };
export type TutorVideoLibrary = { providers: Record<TutorVideo["provider"], boolean>; videos: TutorVideo[] };

export function getTutorVideoLibrary(): Promise<TutorVideoLibrary> {
  return tutorFetch<TutorVideoLibrary>("/tutor/videos/");
}

export function saveTutorAcademicRecord(reference: string, record: TutorAcademicRecord): Promise<TutorAcademicRecord> {
  return tutorFetch<TutorAcademicRecord>(`/tutor/bookings/${encodeURIComponent(reference)}/academic/`, "PATCH", record);
}
