import type { Metadata } from "next";
import { Suspense } from "react";
import Link from "next/link";
import { requireVerifiedStudent } from "@/lib/auth";
import { subscriptionRequest, type CurriculumSubscription } from "@/lib/subscription-api";
import { StudentDashboardShell } from "@/components/site/student-dashboard-shell";

export const dynamic = "force-dynamic";
export const metadata: Metadata = { title: "My subscriptions", robots: { index: false, follow: false } };

function SubscriptionSkeleton() {
  return <section aria-label="Loading your subscriptions" role="status" className="grid gap-3">
    <div aria-hidden="true" className="min-h-28 rounded-2xl border border-[#dce4ef] bg-white p-5">
      <div className="h-4 w-36 rounded bg-[#e9eff7]" />
      <div className="mt-4 h-4 w-28 rounded bg-[#f0f4fa]" />
    </div>
    <div aria-hidden="true" className="min-h-28 rounded-2xl border border-[#dce4ef] bg-white" />
    <span className="sr-only">Loading your subscription orders</span>
  </section>;
}

async function SubscriptionRows() {
  let rows: CurriculumSubscription[] | null = null;
  try {
    const response = await subscriptionRequest();
    if (response.ok) {
      const result: unknown = await response.json();
      if (Array.isArray(result)) rows = result as CurriculumSubscription[];
    }
  } catch { /* Navigation stays available if the private service is temporarily down. */ }
  if (rows === null) return <p role="alert" className="rounded-2xl border border-[#f2d28d] bg-[#fff8e7] p-6 text-[#765314]">Subscriptions could not be loaded. Try refreshing this page.</p>;
  if (!rows.length) return <section className="rounded-2xl border border-dashed border-[#bbcce4] bg-white p-7">
    <h2 className="text-xl font-semibold text-[#0b2a5b]">No subscription orders yet</h2>
    <p className="mt-2 text-sm text-[#455775]">Once you choose a plan, you can check its payment and access here.</p>
  </section>;
  return <ul className="grid gap-3 sm:grid-cols-2">
    {rows.map((row) => <li key={row.reference} className="min-w-0 rounded-2xl border border-[#dce4ef] bg-white p-5">
      <p className="break-words font-semibold text-[#0b2a5b]">{row.curriculum_label} · {row.months} months</p>
      <p className="mt-2 text-sm text-[#455775]">{row.active ? "Access active" : row.status === "pending" ? "Awaiting verification" : "No active access"}</p>
      <Link className="mt-3 inline-flex min-h-11 items-center text-sm font-semibold text-[#1f5bbd] underline-offset-4 hover:underline focus-visible:outline-2 focus-visible:outline-offset-2" href={`/subscriptions/status?reference=${encodeURIComponent(row.reference)}`} prefetch={false}>View subscription<span className="sr-only"> for {row.curriculum_label}</span></Link>
    </li>)}
  </ul>;
}

export default async function MySubscriptions() {
  await requireVerifiedStudent("/dashboard/subscriptions");
  return <StudentDashboardShell active="subscriptions" title="My subscriptions" description="See your course plans, payment status and when your access ends."
    headerAside={<Link href="/subscriptions" prefetch={false} className="inline-flex min-h-11 items-center justify-center self-start rounded-xl border border-[#cbd7e7] bg-white px-4 text-sm font-semibold text-[#1f5bbd] hover:bg-[#edf3ff] focus-visible:outline-2 focus-visible:outline-offset-2">Compare plans</Link>}>
    <Suspense fallback={<SubscriptionSkeleton />}>
      <SubscriptionRows />
    </Suspense>
  </StudentDashboardShell>;
}
