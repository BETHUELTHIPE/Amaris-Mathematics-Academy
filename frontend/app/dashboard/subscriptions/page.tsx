import Link from "next/link";
import { requireVerifiedStudent } from "@/lib/auth";
import { subscriptionRequest, type CurriculumSubscription } from "@/lib/subscription-api";

export const dynamic = "force-dynamic";
export const metadata = { title: "My subscriptions", robots: { index: false, follow: false } };

export default async function MySubscriptions() {
  await requireVerifiedStudent("/dashboard/subscriptions");
  const response = await subscriptionRequest();
  const rows = response.ok ? await response.json() as CurriculumSubscription[] : null;
  return <main className="mx-auto max-w-3xl px-4 py-8">
    <Link className="underline" href="/dashboard">Back to dashboard</Link>
    <h1 className="mt-4 text-3xl font-bold">My subscriptions</h1>
    <Link className="mt-4 inline-block underline" href="/subscriptions">Compare plans</Link>
    {rows === null ? <p role="status">Subscriptions could not be loaded.</p> : rows.length ? <ul className="mt-5 grid gap-3">
      {rows.map((row) => <li key={row.reference} className="min-w-0 rounded-xl border p-4">
        <p className="font-semibold">{row.curriculum_label} · {row.months} months</p>
        <p>{row.active ? "Access active" : row.status === "pending" ? "Awaiting verification" : "No active access"}</p>
        <Link className="underline" href={`/subscriptions/status?reference=${row.reference}`} prefetch={false}>View subscription</Link>
      </li>)}
    </ul> : <p className="mt-4">No subscription orders.</p>}
  </main>;
}
