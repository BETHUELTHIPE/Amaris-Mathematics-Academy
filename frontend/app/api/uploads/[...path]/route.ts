import { NextResponse } from "next/server";
import { env } from "cloudflare:workers";
import { assistantRequestOrigin } from "@/lib/assistant-request-origin";
import { normalizeCmsApiBaseUrl } from "@/lib/cms-api-url";
import { libraryToken, LibraryError } from "@/lib/library-api";
import { boundedBody, libraryFailure, privateLibraryHeaders } from "@/lib/library-http";

// Only upload details pass through here. The files go straight from the browser to private storage.
export const dynamic = "force-dynamic";
type Context = { params: Promise<{ path: string[] }> };
const uuid = "[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}";
const purpose = "(?:video-request|tutor-application|homework|library)";
const routes = {
  POST: new RegExp(`^${purpose}(?:/${uuid}/finish)?$`),
  GET: new RegExp(`^${purpose}/${uuid}/parts/[1-9][0-9]{0,2}$`),
};

async function forward(request: Request, { params }: Context, method: "GET" | "POST"): Promise<Response> {
  try {
    const path = (await params).path.join("/");
    if (!routes[method].test(path)) throw new LibraryError(404, "Upload not found.");
    if (method === "POST" && request.headers.get("origin") !== assistantRequestOrigin(request)) {
      throw new LibraryError(403, "Upload files from the Amaris website.");
    }
    const token = await libraryToken();
    const bindings = env as unknown as { CMS_API_URL?: string };
    const base = bindings.CMS_API_URL || process.env.CMS_API_URL;
    if (!base) throw new LibraryError(503, "Uploads are temporarily unavailable.");
    const response = await fetch(`${normalizeCmsApiBaseUrl(base)}/uploads/${path}/`, {
      method, cache: "no-store", redirect: "manual",
      headers: { Accept: "application/json", "Content-Type": "application/json", Authorization: `Bearer ${token}` },
      body: method === "POST" ? await (await boundedBody(request, 4096)).text() : undefined,
      // Checking a 1 GB file takes the server several seconds.
      signal: AbortSignal.timeout(path.endsWith("/finish") ? 120_000 : 15_000),
    });
    const result = await response.json().catch(() => ({})) as Record<string, unknown>;
    if (!response.ok) {
      const detail = Array.isArray(result.detail) ? result.detail[0] : result.detail;
      throw new LibraryError(response.status, typeof detail === "string" ? detail : "The file was not accepted. Please try again.");
    }
    return NextResponse.json(result, { status: response.status, headers: privateLibraryHeaders });
  } catch (error) {
    // 504, not 503: the browser should ask again, not fall back to a small-file upload.
    return libraryFailure(error instanceof LibraryError ? error : new LibraryError(504, "The upload service did not answer. Please try again."));
  }
}

export const GET = (request: Request, context: Context) => forward(request, context, "GET");
export const POST = (request: Request, context: Context) => forward(request, context, "POST");
