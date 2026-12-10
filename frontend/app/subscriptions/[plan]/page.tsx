import { notFound } from "next/navigation";
import Link from "next/link";
import { Header } from "@/components/site/header";
import { Footer } from "@/components/site/footer";
import { requireVerifiedStudent } from "@/lib/auth";
import { subscriptionsSandboxEnabled } from "@/lib/subscription-api";
import { subscriptionCurricula, subscriptionPlan, subscriptionPrice, subscriptionSupport } from "@/lib/subscription-plans";

export const dynamic = "force-dynamic";
export const metadata = { title: "Curriculum plan", robots: { index: false, follow: false } };

export default async function PlanPage({ params, searchParams }: {
  params: Promise<{ plan: string }>; searchParams: Promise<{ issue?: string }>;
}) {
  const plan = subscriptionPlan((await params).plan);
  if (!plan) notFound();
  const enabled = subscriptionsSandboxEnabled();
  if (enabled) await requireVerifiedStudent(`/subscriptions/${plan.slug}`);
  const issue = (await searchParams).issue;
  return <>
    <Header />
    <main className="mx-auto w-full max-w-2xl px-4 py-10 sm:px-6">
      <Link href="/subscriptions" className="underline">All plans</Link>
      <h1 className="mt-3 text-3xl font-bold text-[#102745]">{plan.title}</h1>
      <p className="mt-3 font-semibold">{subscriptionPrice(plan.price)} upfront for {plan.months} calendar months</p>
      <p className="mt-3">{subscriptionSupport.weeklySessions} and published course access in your chosen curriculum. No automatic renewal.</p>
      <p className="mt-3">{subscriptionSupport.scheduling}</p>
      {issue ? <p role="alert" className="mt-4 rounded-md border border-rose-300 bg-rose-50 p-3">Checkout could not start. If a different plan is still pending, view your subscriptions or retry after its checkout window closes.</p> : null}
      {enabled ? <form action="/subscriptions/checkout" method="post" className="mt-7 grid min-w-0 gap-3 rounded-2xl border p-4">
        <p className="font-semibold">PayFast Sandbox only. No real payment.</p>
        <input type="hidden" name="plan" value={plan.slug} />
        <input type="hidden" name="checkout_key" value={crypto.randomUUID()} />
        <label htmlFor="curriculum" className="font-semibold">Choose one curriculum</label>
        <select className="w-full min-w-0 rounded-md border px-3 py-2" id="curriculum" name="curriculum" required defaultValue="">
          <option value="" disabled>Choose a curriculum</option>
          {subscriptionCurricula.map((entry) => <option key={entry.value} value={entry.value}>{entry.label}</option>)}
        </select>
        <button className="rounded-md bg-[#102745] px-4 py-3 font-semibold text-white" type="submit">Create Sandbox checkout</button>
      </form> : <p className="mt-5">Subscription checkout is not open.</p>}
    </main>
    <Footer />
  </>;
}
