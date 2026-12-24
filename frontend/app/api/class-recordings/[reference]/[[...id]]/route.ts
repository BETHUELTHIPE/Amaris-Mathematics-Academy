import { NextResponse } from "next/server";
import { openStudentClassRecording } from "@/lib/student-api";
import { getSiteUrl } from "@/lib/supabase/config";
import { TutorApiError, tutorFetch } from "@/lib/tutor-api";

export const dynamic = "force-dynamic";
const privateHeaders = { "Cache-Control": "private, no-store", "Referrer-Policy": "no-referrer" };
type Context = { params: Promise<{ reference: string; id?: string[] }> };

const answer = (body: unknown, status: number) => NextResponse.json(body, { status, headers: privateHeaders });

/** The backend path for this booking, or null when the address is malformed. */
async function target(context: Context): Promise<{ booking: string; id: string } | null> {
  const { reference, id = [] } = await context.params;
  if (!/^[A-Za-z0-9_-]{1,100}$/.test(reference) || id.length > 1 || (id.length === 1 && !/^[1-9]\d{0,18}$/.test(id[0]))) return null;
  return { booking: `bookings/${reference}/recordings/`, id: id[0] ?? "" };
}

/** Open the video for its own student, or its own tutor with ?role=tutor. */
export async function GET(request: Request, context: Context): Promise<Response> {
  const path = await target(context);
  if (!path?.id) return new Response("Recording not found.", { status: 404, headers: privateHeaders });
  try {
    const tutor = new URL(request.url).searchParams.get("role") === "tutor";
    const { url } = tutor
      ? await tutorFetch<{ url: string }>(`/tutor/${path.booking}${path.id}/`)
      : await openStudentClassRecording(`/student/live-classes/${path.booking}${path.id}/`);
    const link = new URL(url);
    if (link.protocol !== "https:" || !link.hostname.endsWith(".amazonaws.com")) throw new Error("Unexpected video address.");
    return NextResponse.redirect(link, { status: 303, headers: privateHeaders });
  } catch {
    return new Response("This recording is not available. Sign in with the account that booked or taught the class.", {
      status: 404, headers: privateHeaders,
    });
  }
}

async function tutorChange(request: Request, context: Context, method: "POST" | "DELETE"): Promise<Response> {
  if (request.headers.get("origin") !== new URL(getSiteUrl()).origin) {
    return answer({ detail: "Use the Amaris tutor dashboard." }, 403);
  }
  const path = await target(context);
  if (!path || (method === "DELETE" && !path.id)) return answer({ detail: "Recording not found." }, 404);
  try {
    if (method === "DELETE") {
      await tutorFetch(`/tutor/${path.booking}${path.id}/`, "DELETE");
      return answer({}, 200);
    }
    if (path.id) return answer(await tutorFetch(`/tutor/${path.booking}${path.id}/`, "POST"), 200);
    const raw = await request.text();
    if (raw.length > 2048) return answer({ detail: "Upload details are too large." }, 413);
    const { filename, size } = JSON.parse(raw) as { filename?: unknown; size?: unknown };
    return answer(await tutorFetch(`/tutor/${path.booking}`, "POST", { filename, size }), 201);
  } catch (error) {
    if (error instanceof TutorApiError) return answer({ detail: error.message }, error.status);
    return answer({ detail: "The upload details could not be read." }, 400);
  }
}

/** Start an upload, or confirm a finished one when the address names it. */
export const POST = (request: Request, context: Context) => tutorChange(request, context, "POST");
/** Take back a wrong video. */
export const DELETE = (request: Request, context: Context) => tutorChange(request, context, "DELETE");
