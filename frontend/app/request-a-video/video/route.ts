import { getStudentIdentity } from "@/lib/auth";
import { streamStudentRequestedVideo } from "@/lib/student-api";

export const dynamic = "force-dynamic";

export async function GET(request: Request): Promise<Response> {
  const reference = new URL(request.url).searchParams.get("reference")?.trim() ?? "";
  if (!/^[A-Za-z0-9_-]{1,120}$/.test(reference)) {
    return new Response("Invalid video request reference.", {
      status: 400,
      headers: { "Cache-Control": "private, no-store" },
    });
  }
  const student = await getStudentIdentity();
  if (!student || !student.emailVerified) {
    const location = student
      ? `/verify-email?email=${encodeURIComponent(student.email)}`
      : `/login?next=${encodeURIComponent(`/request-a-video/confirmation?reference=${encodeURIComponent(reference)}`)}`;
    return new Response(null, {
      status: 307,
      headers: { Location: location, "Cache-Control": "private, no-store" },
    });
  }
  try {
    const range = request.headers.get("range") || undefined;
    if (range && !/^bytes=(?:[0-9]{1,16}-[0-9]{0,16}|-[0-9]{1,16})$/.test(range)) {
      return new Response(null, { status: 416, headers: { "Cache-Control": "private, no-store" } });
    }
    const video = await streamStudentRequestedVideo(reference, range);
    if (video.status === 416) {
      return new Response(null, { status: 416, headers: { "Cache-Control": "private, no-store" } });
    }
    if (!video.ok || video.headers.get("content-type")?.split(";")[0] !== "video/mp4") {
      return new Response("Video unavailable.", {
        status: 404,
        headers: { "Cache-Control": "private, no-store" },
      });
    }
    const headers = new Headers({
      "Content-Type": "video/mp4",
      "Content-Disposition": "inline",
      "Cache-Control": "private, no-store",
      "X-Content-Type-Options": "nosniff",
    });
    const contentRange = video.headers.get("content-range") || "";
    if (video.status === 206) {
      if (!/^bytes [0-9]+-[0-9]+\/[0-9]+$/.test(contentRange)) {
        return new Response(null, { status: 502, headers });
      }
      headers.set("Content-Range", contentRange);
    }
    const length = video.headers.get("content-length") || "";
    if (/^[0-9]{1,16}$/.test(length) && !video.headers.get("content-encoding")) {
      headers.set("Content-Length", length);
    }
    if (video.headers.get("accept-ranges") === "bytes") headers.set("Accept-Ranges", "bytes");
    return new Response(video.body, { status: video.status === 206 ? 206 : 200, headers });
  } catch {
    return new Response("Video unavailable.", {
      status: 503,
      headers: { "Cache-Control": "private, no-store" },
    });
  }
}

