import { getVerifiedStudentRequestToken } from "@/lib/auth";
import { LibraryError } from "@/lib/library-api";
import { boundedBody } from "@/lib/library-http";
import { requestStudentMathTopic } from "@/lib/student-api";

export const dynamic = "force-dynamic";
type Context = { params: Promise<{ parts?: string[] }> };
const headers = { "Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff" };
const error = (detail: string, status: number) => Response.json({ detail }, { status, headers });
const uuid = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

async function forward(request: Request, context: Context, method: "GET" | "POST") {
  const { parts = [] } = await context.params;
  if (parts.length > 1 || (parts.length === 1 && (method === "POST" || !uuid.test(parts[0])))) return error("Lesson not found.", 404);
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
    const body = method === "POST" ? await boundedBody(request, 1536) : undefined;
    const upstream = await requestStudentMathTopic(parts[0] ?? "", method, body, token);
    if (upstream.headers.get("content-type")?.split(";")[0] !== "application/json") return error("Topic lessons are temporarily unavailable.", 503);
    return new Response(upstream.body, { status: upstream.status, headers: { ...headers, "Content-Type": "application/json" } });
  } catch (caught) {
    if (caught instanceof LibraryError) return error(caught.message, caught.status);
    return error("Topic lessons are temporarily unavailable.", 503);
  }
}
export async function GET(request: Request, context: Context) { return forward(request, context, "GET"); }
export async function POST(request: Request, context: Context) { return forward(request, context, "POST"); }

