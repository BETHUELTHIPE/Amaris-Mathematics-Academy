import { env } from "cloudflare:workers";
import { NextResponse } from "next/server";
import { assistantRequestOrigin } from "@/lib/assistant-request-origin";
import { getVerifiedStudentRequestToken } from "@/lib/auth";
import { normalizeCmsApiBaseUrl } from "@/lib/cms-api-url";
import { boundedBody } from "@/lib/library-http";
import { fetchPrivateUpstream } from "@/lib/private-upstream";

export const dynamic = "force-dynamic";
const headers = { "Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff" };

function json(payload: unknown, status = 200) {
  return NextResponse.json(payload, { status, headers });
}

async function proxy(request: Request) {
  const write = request.method === "POST";
  if (write && request.headers.get("origin") !== assistantRequestOrigin(request)) {
    return json({ detail: "Open the support box from your Amaris student dashboard." }, 403);
  }
  try {
    const token = await getVerifiedStudentRequestToken();
    if (!token) return json({ detail: "Sign in with a verified email to open the support box." }, 401);
    const worker = env as unknown as { CMS_API_URL?: string };
    const base = worker.CMS_API_URL || process.env.CMS_API_URL;
    if (!base) throw new Error("Support backend is not configured.");
    let body: string | undefined;
    if (write) {
      try {
        if (!request.headers.get("content-type")?.startsWith("application/json")) throw new Error();
        const input: unknown = JSON.parse(await (await boundedBody(request, 12_000)).text());
        if (!input || typeof input !== "object" || Array.isArray(input)) throw new Error();
        body = JSON.stringify(input);
      } catch {
        return json({ detail: "Enter a valid message or response." }, 400);
      }
    }
    const destination = new URL(`${normalizeCmsApiBaseUrl(base)}/student/support/`);
    const before = new URL(request.url).searchParams.get("before");
    if (!write && before) destination.searchParams.set("before", before);
    const result = await fetchPrivateUpstream(destination.toString(), {
      method: request.method,
      headers: { Authorization: `Bearer ${token}`, Accept: "application/json", "Content-Type": "application/json" },
      body,
      cache: "no-store",
      signal: AbortSignal.timeout(20_000),
    });
    if (![200, 400, 401, 403, 404, 409, 429].includes(result.status)) throw new Error("Support request failed.");
    return json(await result.json(), result.status);
  } catch {
    return json({ detail: "The support box is temporarily unavailable. Please try again." }, 503);
  }
}

export const GET = proxy;
export const POST = proxy;
