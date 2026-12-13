import { getVerifiedStudentRequestToken } from "@/lib/auth";
import { boundedBody } from "@/lib/library-http";
import { LibraryError } from "@/lib/library-api";
import { requestStudentMathVault } from "@/lib/student-api";

export const dynamic = "force-dynamic";
type Props = { params: Promise<{ parts?: string[] }> };
const headers = {
  "Cache-Control": "private, no-store",
  "Cross-Origin-Resource-Policy": "same-origin",
  "X-Content-Type-Options": "nosniff",
  "Referrer-Policy": "no-referrer",
};
function error(detail: string, status: number) {
  return Response.json({ detail }, { status, headers });
}
function sameOrigin(request: Request) {
  const expected = new URL(request.url);
  const protocol = request.headers.get("x-forwarded-proto")?.split(",")[0]?.trim();
  if (protocol === "http" || protocol === "https") expected.protocol = `${protocol}:`;
  return request.headers.get("origin") === expected.origin &&
    (!request.headers.has("sec-fetch-site") || request.headers.get("sec-fetch-site") === "same-origin");
}
const uuid = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

async function requestVault(request: Request, props: Props, method: "GET" | "POST" | "PUT" | "DELETE") {
  const parts = (await props.params).parts ?? [];
  const [id, action, number] = parts;
  const root = parts.length === 0;
  const item = parts.length === 1 && uuid.test(id);
  const watch = parts.length === 2 && uuid.test(id) && action === "watch";
  const progress = parts.length === 2 && uuid.test(id) && action === "progress";
  const finish = parts.length === 2 && uuid.test(id) && action === "finish";
  const part = parts.length === 3 && uuid.test(id) && action === "parts" && /^(?:[1-9]|[1-3][0-9])$/.test(number);
  if (!(method === "GET" && (root || watch || progress) || method === "POST" && (root || finish || progress)
    || method === "PUT" && part || method === "DELETE" && item)) {
    return error("Not found.", 404);
  }
  if (method !== "GET" && !sameOrigin(request)) return error("Cross-site requests are not allowed.", 403);
  if (method === "GET" && !["same-origin", "none", null].includes(request.headers.get("sec-fetch-site"))) {
    return error("Sign in to the student dashboard to view this file.", 403);
  }
  try {
    const token = await getVerifiedStudentRequestToken();
    if (!token) return error("Sign in with your verified student account.", 401);
    const mime = request.headers.get("content-type")?.split(";")[0];
    if (method === "PUT" && mime !== "application/octet-stream" || method === "POST" && (root || progress) && mime !== "application/json") {
      return error("Unsupported upload format.", 415);
    }
    const body = part ? await boundedBody(request, 5 * 1024 * 1024)
      : method === "POST" && (root || progress) ? await boundedBody(request, progress ? 1024 : 20_000) : undefined;
    const query = new URLSearchParams();
    if (method === "GET" && root) {
      const params = new URL(request.url).searchParams;
      const offset = params.get("offset"), kind = params.get("kind"), date = params.get("date"), text = params.get("q");
      if (offset !== null && !/^[0-9]{1,9}$/.test(offset)) return error("Invalid library page.", 400);
      if (kind && !["source", "lesson"].includes(kind) || date && !/^[0-9]{4}-[0-9]{2}-[0-9]{2}$/.test(date)
        || text && text.length > 100) return error("Invalid library filter.", 400);
      if (offset) query.set("offset", offset);
      if (kind) query.set("kind", kind);
      if (date) query.set("date", date);
      if (text) query.set("q", text);
    }
    const route = root ? query.size ? `?${query}` : "" : parts.join("/") + "/";
    const res = await requestStudentMathVault(route, method, {
      body, contentType: body ? mime : undefined, range: watch ? request.headers.get("range") ?? undefined : undefined,
      signal: request.signal, token,
    });
    const output = new Headers(headers);
    for (const key of ["Content-Type", "Content-Length", "Content-Range", "Accept-Ranges", "Content-Disposition", "Retry-After"]) {
      const value = res.headers.get(key);
      // Fetch may decompress a response; don't copy its original compressed length.
      if (value && !(key === "Content-Length" && res.headers.has("Content-Encoding"))) output.set(key, value);
    }
    return new Response(res.status === 204 ? null : res.body, { status: res.status, headers: output });
  } catch (caught) {
    if (caught instanceof LibraryError) return error(caught.message, caught.status);
    return error("Private S3 storage is temporarily unavailable. Please try again.", 503);
  }
}

export const GET = (request: Request, props: Props) => requestVault(request, props, "GET");
export const POST = (request: Request, props: Props) => requestVault(request, props, "POST");
export const PUT = (request: Request, props: Props) => requestVault(request, props, "PUT");
export const DELETE = (request: Request, props: Props) => requestVault(request, props, "DELETE");
