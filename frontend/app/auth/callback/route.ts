import { NextResponse, type NextRequest } from "next/server";
import { safeRelativePath } from "@/lib/auth";
import { googleSignInErrorPath } from "@/lib/google-sign-in";
import { getSiteUrl } from "@/lib/supabase/config";
import { createSupabaseServerClient } from "@/lib/supabase/server";

export async function GET(request: NextRequest) {
  const code = request.nextUrl.searchParams.get("code");
  const next = safeRelativePath(request.nextUrl.searchParams.get("next"));

  if (!code) {
    return redirectToSignIn(next, "failed");
  }

  const supabase = await createSupabaseServerClient();
  const { error } = await supabase.auth.exchangeCodeForSession(code);

  if (error) {
    console.error("student_google_callback_failed", {
      code: typeof error.code === "string" ? error.code : "oauth_exchange_failed",
      status: error.status,
    });
    return redirectToSignIn(next, "failed");
  }

  const {
    data: { user },
    error: userError,
  } = await supabase.auth.getUser();

  if (userError || !user?.email_confirmed_at) {
    // Do not retain a session created by an unverified OAuth identity.
    await supabase.auth.signOut({ scope: "local" });
    return redirectToSignIn(next, "unverified");
  }

  return NextResponse.redirect(new URL(next, getSiteUrl()));
}

function redirectToSignIn(next: string, reason: "failed" | "unverified") {
  return NextResponse.redirect(new URL(googleSignInErrorPath(next, reason), getSiteUrl()));
}
