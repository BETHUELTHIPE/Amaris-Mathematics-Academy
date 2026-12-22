import { getVerifiedStudentRequestToken } from "@/lib/auth";
import { requestExamPreparations } from "@/lib/student-api";

export const dynamic = "force-dynamic";
const headers = { "Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff" };

export async function GET(request: Request) {
  try {
    const token = await getVerifiedStudentRequestToken();
    if (!token) return Response.json({ detail: "Sign in to your verified student account." }, { status: 401, headers });
    const params = new URL(request.url).searchParams;
    const allowed = ["curriculum", "level", "subject", "language", "topic", "year", "sitting", "paper", "page", "memo"];
    const query = new URLSearchParams();
    for (const key of allowed) {
      const values = params.getAll(key);
      if (values.length > 1 || (values[0]?.length ?? 0) > 100) return Response.json({ detail: "Invalid filter." }, { status: 400, headers });
      if (values.length) query.set(key, values[0]);
    }
    const upstream = await requestExamPreparations(query.toString(), token);
    if (upstream.headers.get("content-type")?.split(";")[0] !== "application/json") throw new Error("Invalid response");
    return new Response(upstream.body, { status: upstream.status, headers: { ...headers, "Content-Type": "application/json" } });
  } catch {
    return Response.json({ detail: "Exam preparations are temporarily unavailable." }, { status: 503, headers });
  }
}
