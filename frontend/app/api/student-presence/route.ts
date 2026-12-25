import { env } from "cloudflare:workers";
import { assistantRequestOrigin } from "@/lib/assistant-request-origin";
import { getVerifiedStudentRequestToken } from "@/lib/auth";
import { normalizeCmsApiBaseUrl } from "@/lib/cms-api-url";
import { boundedBody } from "@/lib/library-http";
import { fetchPrivateUpstream } from "@/lib/private-upstream";

export const dynamic = "force-dynamic";

const answer = (status: number) => new Response(null, {
  status,
  headers: { "Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff" },
});

/** The page a signed-in student is looking at, for the academy's live student list. */
export async function POST(request: Request) {
  if (request.headers.get("origin") !== assistantRequestOrigin(request)) return answer(403);
  let path: unknown;
  try {
    path = JSON.parse(await (await boundedBody(request, 1_000)).text())?.path;
  } catch {
    return answer(400);
  }
  if (typeof path !== "string" || !/^\/[^?#\s]{0,399}$/.test(path)) return answer(400);
  try {
    const token = await getVerifiedStudentRequestToken();
    if (!token) return answer(401);
    const worker = env as unknown as { CMS_API_URL?: string };
    const base = worker.CMS_API_URL || process.env.CMS_API_URL;
    if (!base) return answer(503);
    const result = await fetchPrivateUpstream(`${normalizeCmsApiBaseUrl(base)}/student/presence/`, {
      method: "POST",
      headers: { Authorization: `Bearer ${token}`, Accept: "application/json", "Content-Type": "application/json" },
      body: JSON.stringify({ path }),
      cache: "no-store",
      signal: AbortSignal.timeout(8_000),
    });
    await result.body?.cancel().catch(() => undefined);
    return answer([204, 401, 403, 429].includes(result.status) ? result.status : 503);
  } catch {
    return answer(503);
  }
}
