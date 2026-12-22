import { isMathNarrationMime } from "@/lib/math-narration-content";
import { withFormulaHtml } from "@/lib/math-formula";
import { getStudentIdentity } from "@/lib/auth";
import { boundedBody } from "@/lib/library-http";
import { LibraryError } from "@/lib/library-api";
import { requestStudentMathTutor } from "@/lib/student-api";

const HEADERS = { "Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff" };
const error = (detail: string, status: number) => Response.json({ detail }, { status, headers: HEADERS });

export async function mathTutorPost(request: Request, action: "solve" | "narration" | "generation") {
  const expected = new URL(request.url);
  const protocol = request.headers.get("x-forwarded-proto")?.split(",")[0]?.trim();
  if (protocol === "http" || protocol === "https") expected.protocol = `${protocol}:`;
  const site = request.headers.get("sec-fetch-site");
  if (request.headers.get("origin") !== expected.origin || (site && site !== "same-origin")) {
    return error("Cross-site requests are not allowed.", 403);
  }
  try {
    const student = await getStudentIdentity();
    if (!student?.emailVerified) return error("Sign in with a verified student account.", 401);
    const eligibility = await requestStudentMathTutor("access");
    if (!eligibility.ok) return eligibility.status === 403
      ? error("AI Mathematics Tutor requires a verified Amaris payment.", 403)
      : error("AI Mathematics Tutor is temporarily unavailable.", 503);
    const contentType = request.headers.get("content-type") || "";
    if (!/^application\/json(?:;|$)/i.test(contentType)) {
      return error("Unsupported input format.", 415);
    }
    const body = await boundedBody(request, 20_000);
    const response = await requestStudentMathTutor(action, body, contentType);
    const mime = response.headers.get("content-type")?.split(";")[0];
    if (mime !== "application/json" && !(action === "narration" && response.ok && mime && isMathNarrationMime(mime))) {
      return error("AI Mathematics Tutor is temporarily unavailable.", 503);
    }
    const retryAfter = response.headers.get("retry-after");
    const content = action === "solve" && response.ok ? JSON.stringify(withFormulaHtml(await response.json())) : response.body;
    return new Response(content, {
      status: response.status, headers: { ...HEADERS, "Content-Type": mime, ...(retryAfter ? { "Retry-After": retryAfter } : {}) },
    });
  } catch (caught) {
    if (caught instanceof LibraryError) return error(caught.message, caught.status);
    return error("AI Mathematics Tutor is temporarily unavailable.", 503);
  }
}


export async function mathTutorQuota() {
  try {
    const student = await getStudentIdentity();
    if (!student?.emailVerified) return error("Sign in with a verified student account.", 401);
    const upstream = await requestStudentMathTutor("access");
    if (!upstream.ok) return error("Video lesson quota is unavailable.", upstream.status);
    return new Response(upstream.body, { headers: { ...HEADERS, "Content-Type": "application/json" } });
  } catch {
    return error("Video lesson quota is unavailable.", 503);
  }
}
