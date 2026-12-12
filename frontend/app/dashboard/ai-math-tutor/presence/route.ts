import { env } from "cloudflare:workers";
import { getVerifiedStudentAccessToken } from "@/lib/auth";
import { normalizeCmsApiBaseUrl } from "@/lib/cms-api-url";
import { LibraryError } from "@/lib/library-api";
import { boundedBody } from "@/lib/library-http";
import { fetchPrivateUpstream } from "@/lib/private-upstream";

export const dynamic = "force-dynamic";
const headers = {
  "Cache-Control": "private, no-store",
  "Cross-Origin-Resource-Policy": "same-origin",
  "X-Content-Type-Options": "nosniff",
  "Referrer-Policy": "no-referrer",
};
const problem = (status: number, detail: string) => Response.json({ detail }, { status, headers });

export async function POST(request: Request) {
  const expected = new URL(request.url);
  const scheme = request.headers.get("x-forwarded-proto")?.split(",")[0]?.trim();
  if (scheme === "http" || scheme === "https") expected.protocol = scheme + ":";
  const fetchSite = request.headers.get("sec-fetch-site");
  if (request.headers.get("origin") !== expected.origin || (fetchSite && fetchSite !== "same-origin")) {
    return problem(403, "Cross-site requests are not allowed.");
  }
  if (request.headers.get("content-type")?.split(";")[0].trim().toLowerCase() !== "application/json") {
    return problem(415, "Use JSON format.");
  }
  try {
    const blob = await boundedBody(request, 64);
    let value: unknown;
    try { value = JSON.parse(await blob.text()); }
    catch { return problem(400, "Invalid workspace signal."); }
    if (!value || typeof value !== "object" || Array.isArray(value)) return problem(400, "Invalid workspace signal.");
    const keys = Object.keys(value);
    const stop = keys.length === 1 && keys[0] === "active" && (value as { active?: unknown }).active === false;
    if (keys.length && !stop) return problem(400, "Invalid workspace signal.");

    const token = await getVerifiedStudentAccessToken();
    if (!token) return problem(401, "Sign in with a verified student account.");
    const base = (env as unknown as { CMS_API_URL?: string }).CMS_API_URL || process.env.CMS_API_URL;
    if (!base) return problem(503, "Live status is unavailable.");
    const upstream = await fetchPrivateUpstream(
      normalizeCmsApiBaseUrl(base) + "/student/math-tutor/presence/",
      { method: "POST", headers: { Authorization: "Bearer " + token, "Content-Type": "application/json" },
        body: stop ? '{"active":false}' : "{}", cache: "no-store", signal: AbortSignal.timeout(4_000) },
    );
    await upstream.body?.cancel().catch(() => undefined);
    if (upstream.status === 204) return new Response(null, { status: 204, headers });
    if ([401, 403, 404, 429].includes(upstream.status)) return problem(upstream.status, "Live status is unavailable.");
    return problem(503, "Live status is unavailable.");
  } catch (error) {
    if (error instanceof LibraryError) return problem(error.status, "Invalid workspace signal.");
    return problem(503, "Live status is unavailable.");
  }
}
