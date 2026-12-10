import { NextResponse, type NextRequest } from "next/server";
import { refreshSupabaseSession } from "@/lib/supabase/proxy";
import { createCorrelationReference } from "@/lib/recovery";

const privateRoute = /^\/(?:tutor(?:\/|$)|api\/tutor-applications(?:\/|$)|dashboard(?:\/|$)|documents(?:\/|$)|checkout(?:\/|$)|book-online-live-class(?:\/|$)|request-a-video(?:\/|$)|api\/video-requests(?:\/|$)|login$|register$|forgot-password$|reset-password(?:\/|$)|verify-email$|auth(?:\/|$)|session-expired$|api\/auth-state$)/;
const ingressID = /^AMR-[a-f0-9]{32}$/;

export async function proxy(request: NextRequest) {
  const candidate = request.headers.get("x-correlation-id") ?? "";
  const requestId = ingressID.test(candidate) ? candidate : createCorrelationReference();
  // Record an opaque ID only: never log URL, cookies, body, or headers.
  console.info(JSON.stringify({ event: "request.received", component: "frontend", request_id: requestId }));
  if (privateRoute.test(request.nextUrl.pathname)) {
    return refreshSupabaseSession(request, requestId);
  }
  const headers = new Headers(request.headers);
  headers.set("x-amaris-correlation-id", requestId);
  const response = NextResponse.next({ request: { headers } });
  response.headers.set("x-correlation-id", requestId);
  return response;

}

export const config = {
  matcher: ["/((?!_next/static|_next/image|assets/|favicon.ico|robots.txt|sitemap.xml).*)"],
};
