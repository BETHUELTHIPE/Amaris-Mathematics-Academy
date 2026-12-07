export interface SecurityEnv {
  AUTH_RATE_LIMITER?: RateLimit;
  REGISTER_RATE_LIMITER?: RateLimit;
  CHECKOUT_RATE_LIMITER?: RateLimit;
  PASSWORD_RESET_RATE_LIMITER?: RateLimit;
  CSP_REPORT_ONLY?: string;
}

const protectedPrefixes = ["/dashboard", "/documents", "/checkout", "/learn", "/book-online-live-class/checkout", "/book-online-live-class/confirmation", "/payments", "/api/auth-state"];
const mutatingMethods = new Set(["POST", "PUT", "PATCH", "DELETE"]);
const csp = [
  "default-src 'self'",
  "base-uri 'self'",
  "object-src 'none'",
  "frame-ancestors 'none'",
  "form-action 'self' https://sandbox.payfast.co.za https://www.payfast.co.za",
  "img-src 'self' data: blob: https:",
  "font-src 'self' data:",
  "style-src 'self' 'unsafe-inline'",
  "script-src 'self' 'unsafe-inline'",
  "connect-src 'self' https://*.supabase.co",
  "media-src 'self' https:",
  "frame-src https://www.youtube-nocookie.com",
  "upgrade-insecure-requests",
  "report-uri /api/csp-report",
].join("; ");

export async function rateLimitResponse(request: Request, env: SecurityEnv, pathname: string): Promise<Response | null> {
  if (!mutatingMethods.has(request.method.toUpperCase())) return null;

  let limiter: RateLimit | undefined;
  let scope = "";
  if (pathname === "/login" || pathname.startsWith("/auth/")) {
    limiter = env.AUTH_RATE_LIMITER;
    scope = "auth";
  } else if (pathname === "/register") {
    limiter = env.REGISTER_RATE_LIMITER;
    scope = "register";
  } else if (pathname === "/forgot-password" || pathname === "/reset-password") {
    limiter = env.PASSWORD_RESET_RATE_LIMITER;
    scope = "password-reset";
  } else if (pathname === "/checkout" || pathname.startsWith("/checkout/")) {
    limiter = env.CHECKOUT_RATE_LIMITER;
    scope = "checkout";
  }

  if (!limiter) return null;
  const actor = request.headers.get("cf-connecting-ip") || request.headers.get("x-forwarded-for")?.split(",")[0]?.trim() || "unknown";
  const { success } = await limiter.limit({ key: `${scope}:${actor}` });
  if (success) return null;

  const response = new Response("Too many requests. Please try again shortly.", {
    status: 429,
    headers: { "Retry-After": "60", "Cache-Control": "no-store" },
  });
  return secureResponse(response, pathname, env);
}

export function secureResponse(response: Response, pathname: string, env: SecurityEnv): Response {
  const secured = new Response(response.body, response);
  secured.headers.set("X-Content-Type-Options", "nosniff");
  secured.headers.set("X-Frame-Options", "DENY");
  secured.headers.set("Referrer-Policy", "strict-origin-when-cross-origin");
  secured.headers.set("Permissions-Policy", "camera=(), microphone=(), geolocation=(), payment=(self)");
  secured.headers.set("Cross-Origin-Opener-Policy", "same-origin");
  secured.headers.set("Cross-Origin-Resource-Policy", "same-site");

  if (env.CSP_REPORT_ONLY?.toLowerCase() === "true") {
    secured.headers.set("Content-Security-Policy-Report-Only", csp);
  } else {
    secured.headers.set("Content-Security-Policy", csp);
  }

  if (pathname === "/") {
    secured.headers.append(
      "Link",
      '</amaris-math-hero.webp>; rel=preload; as=image; type="image/webp"; fetchpriority=high',
    );
  }

  if (protectedPrefixes.some((prefix) => pathname === prefix || pathname.startsWith(`${prefix}/`))) {
    secured.headers.set("Cache-Control", "private, no-store, max-age=0");
    secured.headers.append("Vary", "Cookie");
  }
  return secured;
}
