import { requireVerifiedStudent } from "@/lib/auth";
import {
  isSubscriptionReference, sandboxGateway, subscriptionRequest,
  subscriptionsSandboxEnabled, type SubscriptionCheckout,
} from "@/lib/subscription-api";
import { compactForm, htmlEscape, privateHeaders, privateRedirect, sameOriginSubscriptionForm } from "@/lib/subscription-form.server";
import { subscriptionCurriculum, subscriptionPlan, subscriptionPrice } from "@/lib/subscription-plans";

export async function POST(request: Request) {
  if (!subscriptionsSandboxEnabled() || !sameOriginSubscriptionForm(request)) {
    return new Response("Unavailable", { status: 403, headers: privateHeaders });
  }
  await requireVerifiedStudent("/subscriptions");
  let planPath = "/subscriptions";
  try {
    const form = await compactForm(request);
    const plan = subscriptionPlan(form.get("plan") ?? "");
    const curriculum = subscriptionCurriculum(form.get("curriculum") ?? "");
    const key = form.get("checkout_key") ?? "";
    if (plan) planPath = `/subscriptions/${plan.slug}`;
    if (!plan || !curriculum || !/^[A-Za-z0-9_-]{8,64}$/.test(key)) return privateRedirect(`${planPath}?issue=invalid`);
    const result = await subscriptionRequest("checkout/", {
      method: "POST",
      body: JSON.stringify({ curriculum: curriculum.value, months: plan.months, idempotency_key: key }),
    });
    if (!result.ok) return privateRedirect(`${planPath}?issue=checkout`);
    const checkout = await result.json() as SubscriptionCheckout;
    if (checkout.gateway_url !== sandboxGateway || checkout.subscription.gateway_mode !== "sandbox"
      || checkout.subscription.curriculum !== curriculum.value || checkout.subscription.months !== plan.months
      || checkout.subscription.currency !== "ZAR" || checkout.fields.amount !== plan.price.toFixed(2)
      || !isSubscriptionReference(checkout.subscription.reference)) {
      return privateRedirect(`${planPath}?issue=validation`);
    }
    const fields = Object.entries(checkout.fields).map(([name, value]) =>
      `<input type="hidden" name="${htmlEscape(name)}" value="${htmlEscape(value)}">`,
    ).join("");
    return new Response(`<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>PayFast Sandbox checkout</title><main><h1>PayFast Sandbox checkout</h1><p>No real payment will be collected.</p><p>${htmlEscape(curriculum.label)} · ${plan.months} months · ${htmlEscape(subscriptionPrice(plan.price))} upfront</p><form method="post" action="${sandboxGateway}">${fields}<button type="submit">Continue to PayFast Sandbox</button></form><p><a href="/subscriptions/status?reference=${checkout.subscription.reference}">Check subscription status</a></p></main></html>`, {
      status: 200,
      headers: {
        ...privateHeaders,
        "Content-Type": "text/html; charset=utf-8",
        "Content-Security-Policy": "default-src 'none'; form-action https://sandbox.payfast.co.za; frame-ancestors 'none'; base-uri 'none'",
      },
    });
  } catch {
    return privateRedirect(`${planPath}?issue=checkout`);
  }
}
