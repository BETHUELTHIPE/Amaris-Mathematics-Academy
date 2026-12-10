import type { Metadata } from "next";
import Link from "next/link";
import { Header } from "@/components/site/header";
import { Footer } from "@/components/site/footer";
import { requireVerifiedStudent } from "@/lib/auth";
import { getStudentRescheduleState, type StudentRescheduleState } from "@/lib/student-api";

export const dynamic = "force-dynamic";
export const metadata: Metadata = { title: "Request a new class time", robots: { index: false, follow: false } };

const date = new Intl.DateTimeFormat("en-ZA", {
  dateStyle: "medium", timeStyle: "short", timeZone: "Africa/Johannesburg",
});

function format(value: string): string {
  return date.format(new Date(value));
}

export default async function ReschedulePage({ searchParams }: {
  searchParams: Promise<{ reference?: string | string[]; feedback?: string | string[] }>;
}) {
  const { reference: input, feedback } = await searchParams;
  const reference = typeof input === "string" && /^[A-Za-z0-9_-]{1,100}$/.test(input) ? input : "";
  const path = `/book-online-live-class/reschedule?reference=${encodeURIComponent(reference)}`;
  await requireVerifiedStudent(reference ? path : "/dashboard/orders");
  let state: StudentRescheduleState | null = null;
  if (reference) {
    try { state = await getStudentRescheduleState(reference); } catch { state = null; }
  }
  const action = `/api/reschedule/${encodeURIComponent(reference)}`;
  return <main className="min-h-screen bg-[#f5f7fb]">
    <Header />
    <section className="mx-auto max-w-2xl px-4 py-10 sm:px-6 sm:py-16">
      <div className="min-w-0 rounded-3xl border border-[#dce4ef] bg-white p-5 sm:p-9">
        <h1 className="text-3xl font-semibold">Request a new class time</h1>
        <p className="mt-4 text-sm leading-7 text-[#455775]">
          Your current booking, invoice, Zoom link and reminder stay unchanged until a new time is confirmed.
          Submitting a request does not reserve a slot or charge you again.
        </p>
        {feedback === "refresh" && <p role="alert" className="mt-4 text-sm text-[#9b2525]">
          That time is no longer available, or another request is open. Review the latest options below.
        </p>}
        {feedback === "failed" && <p role="alert" className="mt-4 text-sm text-[#9b2525]">
          We could not confirm the request. Check the current state below before trying again.
        </p>}
        {!state ? <p role="alert" className="mt-5 text-sm">This booking is unavailable from your account.</p> : state.pending ? (
          <section aria-label="Request status" className="mt-6 rounded-2xl border border-[#dce4ef] p-4">
            <p role="status" className="font-semibold">
              {state.pending.status === "pending_provider_verification" ? "Pending Zoom and calendar verification" : "Review window closed"}
            </p>
            <p className="mt-2 text-sm">Requested: {format(state.pending.starts_at)} to {format(state.pending.ends_at)} (SAST)</p>
            <p className="mt-2 text-sm">Your class has not moved. Please attend at the original time unless you receive a new confirmation.</p>
            <form method="post" action={action} className="mt-4">
              <input type="hidden" name="intent" value="cancel" />
              <input type="hidden" name="request_id" value={state.pending.id} />
              <button type="submit" className="min-h-11 w-full rounded-full border border-[#b7c5d8] px-4 text-sm font-semibold sm:w-auto">
                Cancel this request
              </button>
            </form>
          </section>
        ) : state.eligible && state.options.length > 0 ? (
          <form method="post" action={action} className="mt-6 grid min-w-0 gap-4">
            <input type="hidden" name="intent" value="request" />
            <input type="hidden" name="previous_slot_id" value={state.current_slot_id} />
            <fieldset className="grid min-w-0 gap-2">
              <legend className="mb-3 font-semibold">Choose a time with the same tutor (SAST)</legend>
              {state.options.map((option) => <label key={option.id} className="flex min-h-11 min-w-0 cursor-pointer items-center gap-3 rounded-xl border border-[#dce4ef] p-3 text-sm">
                <input type="radio" name="slot_id" value={option.id} required className="size-4 shrink-0" />
                <span>{format(option.starts_at)} to {format(option.ends_at)}</span>
              </label>)}
            </fieldset>
            <button type="submit" className="min-h-11 w-full rounded-full bg-[#0b2a5b] px-4 py-2 font-semibold text-white sm:w-fit">
              Submit reschedule request
            </button>
          </form>
        ) : <p role="status" className="mt-5 text-sm">
          {state.eligible ? "No matching times are available yet." : "Only verified and confirmed bookings more than 24 hours ahead can request a new time."}
        </p>}
        <div className="mt-6 flex flex-wrap gap-4 text-sm font-semibold text-[#194f95]">
          <Link href={state ? `/book-online-live-class/confirmation?reference=${encodeURIComponent(reference)}` : "/dashboard/orders"}>
            {state ? "Back to current booking" : "Back to your orders"}
          </Link>
          <Link href="/contact">Contact support</Link>
        </div>
      </div>
    </section>
    <Footer />
  </main>;
}
