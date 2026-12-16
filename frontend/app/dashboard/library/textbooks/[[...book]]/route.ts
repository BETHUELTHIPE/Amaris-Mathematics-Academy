import { getVerifiedStudentRequestToken } from "@/lib/auth";
import { libraryRequest } from "@/lib/library-api";

export const dynamic = "force-dynamic";
const headers = { "Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer" };
const error = (detail: string, status: number) => Response.json({ detail }, { status, headers });

export async function GET(request: Request, { params }: { params: Promise<{ book?: string[] }> }) {
  try {
    const { book = [] } = await params;
    const id = book[0];
    const mode = new URL(request.url).searchParams.get("mode") ?? "download";
    if (book.length > 1 || (id && !/^[a-z0-9-]{1,100}$/.test(id)) || !["read","download"].includes(mode)) return error("Invalid textbook selection.",400);
    const token = await getVerifiedStudentRequestToken();
    if (!token) return error("Sign in to your verified student account.",401);
    const upstream = await libraryRequest("student", id ? "textbooks/" + id + "/?mode=" + mode : "textbooks/", {}, token);
    if (id && upstream.status === 302) {
      const location = upstream.headers.get("location");
      if (!location) throw new Error("Missing textbook URL");
      const url = new URL(location);
      if (url.protocol !== "https:" || url.username || url.password || !/^(?:[a-z0-9.-]+\.)?s3(?:[.-][a-z0-9-]+)?\.amazonaws\.com$/.test(url.hostname)) throw new Error("Invalid storage destination");
      return new Response(null,{status:302,headers:{...headers,Location:location}});
    }
    if (upstream.headers.get("content-type")?.split(";")[0] !== "application/json") throw new Error("Invalid textbook response");
    return new Response(upstream.body,{status:upstream.status,headers:{...headers,"Content-Type":"application/json"}});
  } catch {
    return error("My Library is temporarily unavailable.",503);
  }
}
