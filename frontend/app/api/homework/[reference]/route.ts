import { NextResponse } from "next/server";
import { env } from "cloudflare:workers";
import { assistantRequestOrigin as externalRequestOrigin } from "@/lib/assistant-request-origin";
import { normalizeCmsApiBaseUrl } from "@/lib/cms-api-url";
import { libraryToken, LibraryError } from "@/lib/library-api";
import { boundedBody, libraryFailure, privateLibraryHeaders } from "@/lib/library-http";

export const dynamic = "force-dynamic";
type Context = { params: Promise<{ reference: string }> };

async function backend(reference: string, role: "student" | "tutor", init: RequestInit = {}) {
  if (!/^[A-Za-z0-9_-]{1,100}$/.test(reference)) throw new LibraryError(400, "Invalid booking.");
  const bindings = env as unknown as { CMS_API_URL?: string };
  const base = bindings.CMS_API_URL || process.env.CMS_API_URL;
  if (!base) throw new LibraryError(503, "Homework is temporarily unavailable.");
  const token = await libraryToken();
  const path = role === "student" ? "student/live-classes/bookings" : "tutor/bookings";
  return fetch(`${normalizeCmsApiBaseUrl(base)}/${path}/${encodeURIComponent(reference)}/homework/`, {
    ...init, headers: { Authorization: `Bearer ${token}` }, cache: "no-store", redirect: "manual",
    signal: AbortSignal.timeout(init.method === "POST" ? 90_000 : 30_000),
  });
}

export async function POST(request: Request, { params }: Context): Promise<Response> {
  const { reference } = await params;
  try {
    const origin = externalRequestOrigin(request);
    if (request.headers.get("origin") !== origin) throw new LibraryError(403, "Submit homework from the academy website.");
    const allowed = await backend(reference, "student");
    if (!allowed.ok) throw new LibraryError(allowed.status, "Homework is not available for this booking.");
    const state = await allowed.json() as { assigned: boolean; submitted: boolean };
    if (!state.assigned || state.submitted) throw new LibraryError(409, "Homework is not open for submission.");
    const type = request.headers.get("content-type") || "";
    if (!type.startsWith("multipart/form-data;")) throw new LibraryError(400, "Choose a homework document.");
    const body = await boundedBody(request, 11 * 1024 * 1024);
    const form = await new Response(body, { headers: { "Content-Type": type } }).formData();
    const file = form.get("file");
    const stored = form.get("file_upload");
    const upload = new FormData();
    // The page sends the file straight to private storage and posts its id. Without scripts, the file comes here.
    if (typeof stored === "string" && stored) upload.append("file_upload", stored);
    else if (!(file instanceof File) || !file.size || file.size > 10 * 1024 * 1024) throw new LibraryError(400, "Choose a document up to 10 MB.");
    else upload.append("file", file);
    const response = await backend(reference, "student", { method: "POST", body: upload });
    const target = new URL("/book-online-live-class/confirmation", origin);
    target.searchParams.set("reference", reference);
    target.searchParams.set("homework", response.ok ? "saved" : "failed");
    return NextResponse.redirect(target, { status: 303, headers: privateLibraryHeaders });
  } catch (error) { return libraryFailure(error); }
}

export async function GET(request: Request, { params }: Context): Promise<Response> {
  try {
    if (new URL(request.url).searchParams.get("role") !== "tutor") throw new LibraryError(404, "Document unavailable.");
    const { reference } = await params;
    const response = await backend(reference, "tutor");
    if (response.status === 302) {
      const location = response.headers.get("location");
      if (!location || new URL(location).protocol !== "https:") throw new LibraryError(503, "Homework download is unavailable.");
      return new NextResponse(null, { status: 302, headers: { ...privateLibraryHeaders, Location: location, "Referrer-Policy": "no-referrer" } });
    }
    if (!response.ok) throw new LibraryError(response.status, "Homework download is unavailable.");
    return new NextResponse(response.body, { headers: {
      ...privateLibraryHeaders, "Content-Type": "application/octet-stream",
      "Content-Disposition": response.headers.get("content-disposition") || "attachment",
    } });
  } catch (error) { return libraryFailure(error); }
}
