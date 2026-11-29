import type { NextRequest } from "next/server";
import { refreshSupabaseSession } from "@/lib/supabase/proxy";

export async function proxy(request: NextRequest) {
  return refreshSupabaseSession(request);
}

export const config = {
  matcher: [
    "/tutor/:path*",
    "/api/tutor-applications/:path*",
    "/dashboard/:path*",
    "/api/tutor/forms/:path*",
    "/api/tutor/contracts/:path*",
    "/sponsor/:path*",
    "/api/chat/:path*",
    "/api/library/:path*",
    "/documents/:path*",
    "/checkout/:path*",
    "/book-online-live-class/:path*",
    "/request-a-video/:path*",
    "/api/video-requests/:path*",
    "/login",
    "/register",
    "/forgot-password",
    "/reset-password/:path*",
    "/verify-email",
    "/auth/:path*",
    "/session-expired",
    "/api/auth-state",
  ],
};
