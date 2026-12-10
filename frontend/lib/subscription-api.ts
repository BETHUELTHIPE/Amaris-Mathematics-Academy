import "server-only";
import { env } from "cloudflare:workers";
import { requireVerifiedStudent } from "@/lib/auth";
import { normalizeCmsApiBaseUrl } from "@/lib/cms-api-url";
import { createSupabaseServerClient } from "@/lib/supabase/server";

export type CurriculumSubscription = {
  reference: string;
  curriculum: string;
  curriculum_label: string;
  months: number;
  amount: string;
  currency: "ZAR";
  status: "pending" | "paid" | "refunded" | "review" | "expired" | "cancelled";
  gateway_mode: "sandbox";
  starts_at: string | null;
  ends_at: string | null;
  checkout_expires_at: string;
  active: boolean;
};

export type IncludedSessionRequest = {
  id: string;
  preferred_start: string;
  week_start: string;
  ordinal: number;
  status: "requested";
  duration_minutes: 120;
};

export type SubscriptionCheckout = {
  subscription: CurriculumSubscription;
  gateway_url: string;
  fields: Record<string, string>;
};

export const sandboxGateway = "https://sandbox.payfast.co.za/eng/process";
export const isSubscriptionReference = (value: unknown): value is string =>
  typeof value === "string" && /^SUB-[A-F0-9]{32}$/.test(value);
export const subscriptionsSandboxEnabled = () => process.env.COURSE_SUBSCRIPTIONS_SANDBOX_ENABLED === "true";

export async function subscriptionRequest(path = "", init: RequestInit = {}, asPdf = false) {
  await requireVerifiedStudent("/dashboard/subscriptions");
  const supabase = await createSupabaseServerClient();
  const { data, error } = await supabase.auth.getSession();
  if (error || !data.session?.access_token) throw new Error("Sign in to view your subscriptions.");
  const base = (env as unknown as { CMS_API_URL?: string }).CMS_API_URL || process.env.CMS_API_URL;
  if (!base) throw new Error("Subscription service is unavailable.");
  return fetch(`${normalizeCmsApiBaseUrl(base)}/student/subscriptions/${path}`, {
    ...init,
    headers: {
      Accept: asPdf ? "application/pdf, */*;q=0.8" : "application/json",
      "Content-Type": "application/json",
      Authorization: `Bearer ${data.session.access_token}`,
    },
    cache: "no-store",
    redirect: "error",
    signal: AbortSignal.timeout(12_000),
  });
}

export async function loadSubscription(reference: string): Promise<CurriculumSubscription | null> {
  const response = await subscriptionRequest(`${reference}/`);
  return response.ok ? response.json() : null;
}
