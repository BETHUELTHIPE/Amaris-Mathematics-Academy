import { env } from "cloudflare:workers";
import { NextResponse } from "next/server";
import { assistantRequestOrigin } from "@/lib/assistant-request-origin";
import { getVerifiedStudentAccessToken } from "@/lib/auth";
import { normalizeCmsApiBaseUrl } from "@/lib/cms-api-url";
import { boundedBody } from "@/lib/library-http";

export const dynamic = "force-dynamic";

const headers = { "Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff" };
const unavailable = "Amaris Assistant is temporarily unavailable. Please try again.";

function json(payload: unknown, status = 200) {
  return NextResponse.json(payload, { status, headers });
}

async function proxy(request: Request, onboarding = false) {
  const url = new URL(request.url);
  const write = request.method === "POST";
  if (write && request.headers.get("origin") !== assistantRequestOrigin(request)) {
    return json({ detail: "Open Amaris Assistant from the academy website." }, 403);
  }
  try {
    const token = await getVerifiedStudentAccessToken();
    if (!token) return json({ detail: "Sign in with a verified email to use Amaris Assistant." }, 401);

    const worker = env as unknown as { CMS_API_URL?: string };
    const base = worker.CMS_API_URL || process.env.CMS_API_URL;
    if (!base) return json({ detail: unavailable }, 503);

    let body: string | undefined;
    if (write) {
      if (!request.headers.get("content-type")?.startsWith("application/json")) {
        return json({ detail: "Enter valid assistant details." }, 400);
      }
      try {
        const input: unknown = JSON.parse(await (await boundedBody(request, 12_000)).text());
        if (!input || typeof input !== "object" || Array.isArray(input)) throw new Error();
        body = JSON.stringify(input);
      } catch {
        return json({ detail: "Enter valid assistant details (up to 12 KB)." }, 400);
      }
    }
    const destination = new URL(`${normalizeCmsApiBaseUrl(base)}/assistant/${onboarding ? "onboarding/" : ""}`);
    const before = !write && url.searchParams.get("before");
    if (before) destination.searchParams.set("before", before);

    const response = await fetch(destination, {
      method: request.method,
      headers: { Authorization: `Bearer ${token}`, Accept: "application/json", "Content-Type": "application/json" },
      body,
      cache: "no-store",
      redirect: "manual",
      signal: AbortSignal.timeout(20_000),
    });
    if (![200, 400, 401, 403, 409, 429].includes(response.status)) return json({ detail: unavailable }, 503);
    return json(await response.json(), response.status);
  } catch {
    return json({ detail: unavailable }, 503);
  }
}

export function GET(request: Request) {
  return proxy(request);
}

export function POST(request: Request) {
  return proxy(request, new URL(request.url).searchParams.get("action") === "onboarding");
}
