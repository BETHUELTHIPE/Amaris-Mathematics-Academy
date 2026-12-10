import Link from "next/link";
import { notFound } from "next/navigation";
import { requireVerifiedStudent } from "@/lib/auth";
import { isSubscriptionReference, loadSubscription, subscriptionRequest, type IncludedSessionRequest } from "@/lib/subscription-api";

export const dynamic = "force-dynamic";
export const metadata = { title: "Subscription status", robots: { index: false, follow: false } };
const statuses = { pending: "Awaiting verified payment", paid: "Payment verified", refunded: "Refunded",
  expired: "Checkout expired", cancelled: "Cancelled by the payment provider", review: "Payment under review" };
const sast = (value: string) => new Intl.DateTimeFormat("en-ZA", {
  timeZone: "Africa/Johannesburg", dateStyle: "medium", timeStyle: "short",
}).format(new Date(value));

export default async function SubscriptionStatus({ searchParams }: {
  searchParams: Promise<{ reference?: string; cancelled?: string; session?: string }>;
}) {
  const query = await searchParams;
  if (!isSubscriptionReference(query.reference)) notFound();
  const reference = query.reference;
  await requireVerifiedStudent(`/subscriptions/status?reference=${reference}`);
  const item = await loadSubscription(reference);
  if (!item) notFound();
  const response = await subscriptionRequest(`${reference}/sessions/`);
  const sessions = response.ok ? await response.json() as IncludedSessionRequest[] : null;
  return <main className="mx-auto max-w-2xl px-4 py-8">
    <Link href="/dashboard/subscriptions" className="underline">My subscriptions</Link>
    <h1 className="mt-3 text-3xl font-bold">Subscription status</h1>
    <p className="mt-3 break-all">{reference}</p>
    <p>{item.curriculum_label} · {item.months} calendar months · {statuses[item.status]}</p>
    {item.status === "pending" && query.cancelled ? <p>Checkout was left. Only verified provider information can mark it cancelled.</p> : null}
    {item.ends_at ? <p>Access ends {sast(item.ends_at)} SAST.</p> : null}
    {item.status === "paid" ? <Link href={`/subscriptions/invoice/${reference}`} prefetch={false} className="mt-3 inline-block underline">Download private invoice</Link> : null}
    <h2 className="mt-7 text-xl font-semibold">Included lesson requests</h2>
    <p>Up to two 120-minute requests per South African calendar week. These are not bookings. The academy must confirm a tutor and Zoom details separately.</p>
    {sessions === null ? <p role="status">Requests could not be loaded.</p> : sessions.length ? <ul className="mt-3 space-y-2">
      {sessions.map((row) => <li key={row.id}>{sast(row.preferred_start)} SAST · Requested · {row.duration_minutes} minutes</li>)}
    </ul> : <p className="mt-2">No included lessons requested yet.</p>}
    {query.session ? <p className="mt-4" role="status">{query.session === "requested" ? "Preferred time saved. No tutor has been booked yet." : "The requested time was not saved. Check the term, week limit and overlapping requests."}</p> : null}
    {item.active ? <form method="post" action="/subscriptions/sessions" className="mt-5 grid min-w-0 gap-3 rounded-xl border p-4">
      <input name="reference" type="hidden" value={reference} />
      <label className="font-semibold" htmlFor="preferred_start">Preferred start in South African time</label>
      <input className="box-border w-full min-w-0 max-w-full rounded border px-3 py-2" id="preferred_start" required name="preferred_start" type="datetime-local" />
      <button className="rounded bg-[#102745] px-4 py-3 text-white" type="submit">Request this two-hour lesson</button>
    </form> : null}
  </main>;
}
