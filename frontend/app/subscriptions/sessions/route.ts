import { requireVerifiedStudent } from "@/lib/auth";
import { isSubscriptionReference, subscriptionRequest } from "@/lib/subscription-api";
import { compactForm, privateHeaders, privateRedirect, sameOriginSubscriptionForm } from "@/lib/subscription-form.server";

export async function POST(request: Request) {
  if (!sameOriginSubscriptionForm(request)) return new Response("Unavailable", { status: 403, headers: privateHeaders });
  await requireVerifiedStudent("/dashboard/subscriptions");
  let returnTo = "/dashboard/subscriptions";
  try {
    const form = await compactForm(request);
    const reference = form.get("reference"), start = form.get("preferred_start") ?? "";
    if (!isSubscriptionReference(reference)) return privateRedirect(returnTo);
    returnTo = `/subscriptions/status?reference=${reference}`;
    if (!/^\d{4}-\d\d-\d\dT\d\d:\d\d$/.test(start)) return privateRedirect(`${returnTo}&session=invalid`);
    const upstream = await subscriptionRequest(`${reference}/sessions/`, {
      method: "POST", body: JSON.stringify({ preferred_start: `${start}:00+02:00` }),
    });
    return privateRedirect(`${returnTo}&session=${upstream.ok ? "requested" : "unavailable"}`);
  } catch {
    return privateRedirect(returnTo.includes("?") ? `${returnTo}&session=unavailable` : returnTo);
  }
}
