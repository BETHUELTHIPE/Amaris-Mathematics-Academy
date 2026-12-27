import type { NextRequest } from "next/server";
import { refreshSupabaseSession } from "@/lib/supabase/proxy";

export async function proxy(request: NextRequest) {
  return refreshSupabaseSession(request);
}

export const config = {
  matcher: [
    "/tutor/:path*",
    "/api/tutor-applications/:path*",
    "/school/:path*",
    "/schools/:path*",
    "/join-school/:path*",
    "/api/school-learners/:path*",
    "/dashboard/:path*",
    "/documents/:path*",
    "/checkout/:path*",
    "/book-online-live-class/:path*",
    "/request-a-video/:path*",
    "/api/video-requests/:path*",
    "/login",
    "/register",
    "/teachers/register",
    "/forgot-password",
    "/reset-password/:path*",
    "/verify-email",
    "/auth/:path*",
    "/session-expired",
    "/api/auth-state",
  ],
};
