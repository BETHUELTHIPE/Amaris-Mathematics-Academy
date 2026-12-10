import Link from "next/link";
import { Header } from "@/components/site/header";
import { Footer } from "@/components/site/footer";
import { subscriptionPlans, subscriptionPrice, subscriptionSupport } from "@/lib/subscription-plans";
import { subscriptionsSandboxEnabled } from "@/lib/subscription-api";

export const dynamic = "force-dynamic";
export const metadata = { title: "Curriculum subscriptions", robots: { index: false, follow: false } };

export default function SubscriptionsPage() {
  const enabled = subscriptionsSandboxEnabled();
  return <>
    <Header />
    <main className="mx-auto w-full max-w-5xl px-4 py-10 sm:px-6">
      <p className="text-sm font-semibold uppercase tracking-wide text-[#635126]">Amaris Mathematics Academy</p>
      <h1 className="mt-3 text-4xl font-bold text-[#102745]">Curriculum subscriptions</h1>
      <p className="mt-3 max-w-2xl text-slate-700">{subscriptionSupport.weeklySessions}. Access published courses for one curriculum. Pay once upfront, with no automatic renewal.</p>
      <p className="mt-3 text-slate-700">{enabled ? "Sandbox preview. No real payment is collected." : "Sales are not open. The plans below are for preview only."}</p>
      <div className="mt-7 grid gap-4 sm:grid-cols-2">
        {subscriptionPlans.map((plan) => <article key={plan.slug} className="min-w-0 rounded-2xl border border-[#dce4ef] p-5">
          <h2 className="text-xl font-semibold">{plan.title}</h2>
          <p className="mt-2 font-semibold">{subscriptionPrice(plan.price)} upfront for {plan.months} calendar months</p>
          <p className="my-3">{plan.description}</p>
          <Link className="font-semibold underline" href={`/subscriptions/${plan.slug}`} prefetch={false}>View {plan.months}-month plan</Link>
        </article>)}
      </div>
      {enabled ? <Link className="mt-6 inline-block underline" href="/dashboard/subscriptions" prefetch={false}>My subscriptions</Link> : null}
    </main>
    <Footer />
  </>;
}
