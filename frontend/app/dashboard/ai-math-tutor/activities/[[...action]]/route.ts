import { getVerifiedStudentRequestToken } from "@/lib/auth";
import { boundedBody } from "@/lib/library-http";
import { LibraryError } from "@/lib/library-api";
import { requestStudentMathActivity } from "@/lib/student-api";

export const dynamic = "force-dynamic";
type Context = { params: Promise<{ action?: string[] }> };
const headers = { "Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff" };
const error = (detail: string, status: number) => Response.json({ detail }, { status, headers });

async function forward(request: Request, context: Context) {
  const method = request.method;
  const { action = [] } = await context.params;
  const tail = action.join("/");
  const pdf = method === "GET" && /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\/pdf$/i.test(tail);
  if ((method === "GET" && tail && !pdf) || (method === "POST" && !["", "writing", "submission", "mark", "corrections", "review"].includes(tail))) return error("Not found.", 404);
  try {
    if (method === "POST") {
      const expected = new URL(request.url);
      const proto = request.headers.get("x-forwarded-proto")?.split(",")[0]?.trim();
      if (proto === "http" || proto === "https") expected.protocol = proto + ":";
      const site = request.headers.get("sec-fetch-site");
      if (request.headers.get("origin") !== expected.origin || (site && site !== "same-origin")) return error("Cross-site requests are not allowed.", 403);
      if (!/^application\/json(?:;|$)/i.test(request.headers.get("content-type") ?? "")) return error("Unsupported format.", 415);
    }
    const token = await getVerifiedStudentRequestToken();
    if (!token) return error("Sign in with a verified student account.", 401);
    const body = method === "POST" ? await boundedBody(request, tail === "review" ? 3072 : 1000) : undefined;
    const result = await requestStudentMathActivity(tail, method === "POST" ? "POST" : "GET", body, token);
    const mime = result.headers.get("content-type")?.split(";")[0];
    if (mime !== "application/json" && !(pdf && mime === "application/pdf" && result.ok)) return error("Class activities are temporarily unavailable.", 503);
    const retry = result.headers.get("retry-after");
    return new Response(result.body, { status: result.status, headers: { ...headers, "Content-Type": mime,
      ...(mime === "application/pdf" ? { "Content-Disposition": 'attachment; filename="amaris-marked-activity.pdf"' } : {}),
      ...(retry ? { "Retry-After": retry } : {}) } });
  } catch (caught) {
    if (caught instanceof LibraryError) return error(caught.message, caught.status);
    return error("Class activities are temporarily unavailable.", 503);
  }
}

export async function GET(request: Request, context: Context) { return forward(request, context); }
export async function POST(request: Request, context: Context) { return forward(request, context); }
