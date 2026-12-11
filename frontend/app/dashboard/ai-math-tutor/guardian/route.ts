import { fetchPrivateUpstream } from "@/lib/private-upstream";
import { env } from "cloudflare:workers";
import { getVerifiedStudentAccessToken } from "@/lib/auth";
import { normalizeCmsApiBaseUrl } from "@/lib/cms-api-url";
import { LibraryError } from "@/lib/library-api";
import { boundedBody } from "@/lib/library-http";

export const dynamic = "force-dynamic";
const headers = {
  "Cache-Control": "private, no-store",
  "Cross-Origin-Resource-Policy": "same-origin",
  "Referrer-Policy": "no-referrer",
  "X-Content-Type-Options": "nosniff",
};

function error(status: number, detail: string) {
  return Response.json({ detail }, { status, headers });
}

function sameOrigin(request: Request) {
  const expected = new URL(request.url);
  const protocol = request.headers.get("x-forwarded-proto")?.split(",")[0]?.trim();
  if (protocol === "http" || protocol === "https") expected.protocol = protocol + ":";
  return request.headers.get("origin") === expected.origin &&
    (!request.headers.has("sec-fetch-site") || request.headers.get("sec-fetch-site") === "same-origin");
}

async function proxy(request: Request, method: "GET" | "PUT" | "DELETE") {
  if (method === "GET"
    ? ![null, "none", "same-origin"].includes(request.headers.get("sec-fetch-site"))
    : !sameOrigin(request)) return error(403, "Cross-site requests are not allowed.");
  try {
    const token = await getVerifiedStudentAccessToken();
    if (!token) return error(401, "Sign in with your verified student account.");
    const worker = env as unknown as { CMS_API_URL?: string };
    const base = worker.CMS_API_URL || process.env.CMS_API_URL;
    if (!base) return error(503, "Contact settings are temporarily unavailable.");
    const mime = request.headers.get("content-type")?.split(";")[0];
    if (method === "PUT" && mime !== "application/json") return error(415, "Use JSON format.");
    const body = method === "PUT" ? await boundedBody(request, 1024) : undefined;
    const result = await fetchPrivateUpstream(`${normalizeCmsApiBaseUrl(base)}/student/math-tutor/guardian/`, {
      method,
      body,
      headers: {
        Authorization: `Bearer ${token}`,
        Accept: "application/json",
        ...(body ? { "Content-Type": "application/json" } : {}),
      },
      cache: "no-store",
      signal: AbortSignal.timeout(5000),
    });
    if (method === "DELETE" && result.status === 204) return new Response(null, { status: 204, headers });
    if (result.status === 400) return error(400, "Enter a valid guardian email that is different from yours.");
    if (result.status === 403) return error(403, "Guardian settings require a verified Amaris payment.");
    if (result.status === 404) return error(404, "Guardian settings are unavailable.");
    if (!result.ok || !result.headers.get("content-type")?.startsWith("application/json")) {
      return error(503, "Contact settings are temporarily unavailable.");
    }
    // Forward only the fields the student panel displays.
    const data = await result.json() as { status?: string; email?: string | null };
    return Response.json({ status: data.status, email: data.email ?? null }, { headers });
  } catch (caught) {
    if (caught instanceof LibraryError) return error(caught.status, caught.message);
    return error(503, "Contact settings are temporarily unavailable.");
  }
}

export const GET = (request: Request) => proxy(request, "GET");
export const PUT = (request: Request) => proxy(request, "PUT");
export const DELETE = (request: Request) => proxy(request, "DELETE");
