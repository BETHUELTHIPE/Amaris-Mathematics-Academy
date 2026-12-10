import { requireVerifiedStudent } from "@/lib/auth";
import { createStudentCheckout, StudentCheckoutConflict } from "@/lib/student-api";
import { getSiteUrl } from "@/lib/supabase/config";
import { compactForm, htmlEscape, privateHeaders, privateRedirect } from "@/lib/subscription-form.server";

const sandbox = "https://sandbox.payfast.co.za/eng/process";
const live = "https://www.payfast.co.za/eng/process";
const css = "body{margin:0;background:#f5f7fb;color:#152b4c;font:1rem system-ui,sans-serif}main{box-sizing:border-box;margin:clamp(1rem,8vw,4rem) auto;padding:clamp(1rem,6vw,2rem);max-width:40rem;background:white;border:1px solid #dce4ef;border-radius:1.25rem;overflow-wrap:anywhere}h1{line-height:1.18}p{line-height:1.55}button{font:inherit;font-weight:700;min-height:3rem;padding:.6rem 1rem;background:#0b2a5b;color:white;border:0;border-radius:2rem;cursor:pointer;width:100%}a{color:#1f5bbd}button:focus-visible,a:focus-visible{outline:3px solid #2767d8;outline-offset:3px}";

export async function POST(request: Request, { params }: { params: Promise<{ slug: string }> }) {
  const { slug } = await params;
  if (!/^[A-Za-z0-9_-]{1,200}$/.test(slug)) return new Response("Course not found.", { status: 404, headers: privateHeaders });
  const review = `/checkout/${encodeURIComponent(slug)}`;
  const site = new URL(getSiteUrl());
  if (request.headers.get("origin") !== site.origin || !(request.headers.get("content-type") || "").startsWith("application/x-www-form-urlencoded")) {
    return new Response("Send this form from the academy website.", { status: 403, headers: privateHeaders });
  }
  await requireVerifiedStudent(review);
  try {
    const attempt = (await compactForm(request)).get("attempt") ?? "";
    if (!/^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/.test(attempt)) {
      return privateRedirect(`${review}?checkout=unavailable`);
    }
    const checkout = await createStudentCheckout(slug, attempt);
    const gateway = checkout.gateway_url;
    const reference = checkout.payment_reference;
    const fields = checkout.fields;
    if ((gateway !== sandbox && gateway !== live) || checkout.status !== "pending" || checkout.course.slug !== slug ||
      !/^PF-[A-Za-z0-9_-]{8,64}$/.test(reference) || fields.m_payment_id !== reference || fields.custom_str2 !== slug ||
      !/^\d+\.\d{2}$/.test(fields.amount ?? "") || !/^[0-9a-f]{32}$/.test(fields.signature ?? "") ||
      new URL(fields.return_url).origin !== site.origin || new URL(fields.cancel_url).origin !== site.origin) {
      return privateRedirect(`${review}?checkout=unavailable`);
    }
    const hidden = Object.entries(fields).map(([key, value]) =>
      `<input type="hidden" name="${htmlEscape(key)}" value="${htmlEscape(value)}">`).join("");
    const hash = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(css));
    const styleHash = btoa(String.fromCharCode(...new Uint8Array(hash)));
    return new Response(`<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Secure course checkout | Amaris</title><style>${css}</style></head><body><main><p>Amaris Mathematics Academy</p><h1>${htmlEscape(checkout.course.title)}</h1><p>Amount due: <strong>R${htmlEscape(fields.amount)}</strong></p><p>${gateway === sandbox ? "Sandbox test only. No real money is charged." : "You’ll pay on PayFast. Your order will update when PayFast confirms the payment."}</p><form method="post" action="${gateway}">${hidden}<button type="submit">Continue to PayFast</button></form><p><a href="/dashboard/orders">View orders</a> · <a href="${review}">Back to course review</a></p></main></body></html>`, {
      headers: {
        ...privateHeaders,
        "Content-Type": "text/html; charset=utf-8",
        "Content-Security-Policy": `default-src 'none'; style-src 'sha256-${styleHash}'; form-action ${new URL(gateway).origin}; frame-ancestors 'none'; base-uri 'none'`,
      },
    });
  } catch (error) {
    if (error instanceof StudentCheckoutConflict) {
      if (error.code === "already_paid") return privateRedirect("/dashboard#my-courses");
      if (error.code === "payment_pending") return privateRedirect(`/payments/pending?reference=${encodeURIComponent(error.reference)}`);
      if (error.code === "attempt_closed") return privateRedirect(`${review}?checkout=closed`);
    }
    return privateRedirect(`${review}?checkout=unavailable`);
  }
}
