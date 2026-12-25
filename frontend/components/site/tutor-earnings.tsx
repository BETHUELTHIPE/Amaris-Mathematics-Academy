import Link from "next/link";
import type { TutorEarnings, TutorPaymentHistory } from "@/lib/tutor-api";

const money = (value: string) => new Intl.NumberFormat("en-ZA", {
  style: "currency", currency: "ZAR", minimumFractionDigits: 2,
}).format(Number(value));

const settlementDate = new Intl.DateTimeFormat("en-ZA", {
  day: "numeric", month: "short", year: "numeric", timeZone: "Africa/Johannesburg",
});
const paymentPage = (page: number) => `/tutor/dashboard?payments_page=${page}#confirmed-payments`;

export function TutorPaymentHistoryPanel({ history }: { history?: TutorPaymentHistory }) {
  return (
    <section id="confirmed-payments" aria-labelledby="confirmed-payments-heading" className="mt-7 min-w-0 scroll-mt-8">
      <h3 id="confirmed-payments-heading" className="text-xl font-semibold text-[#0b2a5b]">Confirmed bank payments</h3>
      <p className="mt-2 text-sm leading-6 text-[#60708a]">Transfers appear here after Amaris checks and records settlement.</p>
      {!history ? (
        <p role="status" className="mt-4 rounded-xl bg-[#f1f5fb] p-4 text-sm">Payment history is currently unavailable.</p>
      ) : history.payments.length === 0 ? (
        <p className="mt-4 rounded-xl bg-[#f1f5fb] p-4 text-sm">No confirmed bank payments yet.</p>
      ) : (
        <ul className="mt-4 grid gap-3">
          {history.payments.map((payment) => (
            <li key={payment.reference} className="min-w-0 rounded-xl border border-[#dce4ef] p-4 [overflow-wrap:anywhere]">
              <div className="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-2">
                <h4 className="font-semibold text-[#0b2a5b]">{payment.service}</h4>
                <p className="font-bold text-[#263852]">{money(payment.amount)}</p>
              </div>
              <dl className="mt-3 grid gap-3 text-sm sm:grid-cols-2">
                <div><dt className="text-[#60708a]">Settlement date (SAST)</dt>
                  <dd><time dateTime={payment.settled_at}>{settlementDate.format(new Date(payment.settled_at))}</time></dd>
                </div>
                <div><dt className="text-[#60708a]">Bank reference</dt><dd>{payment.reference}</dd></div>
              </dl>
            </li>
          ))}
        </ul>
      )}
      {history && history.total_pages > 1 && (
        <nav aria-label="Bank payment pages" className="mt-4 flex flex-wrap items-center gap-4 text-sm">
          {history.page > 1 && <Link className="font-semibold text-[#1f5bbd] underline" href={paymentPage(history.page - 1)}>Newer payments</Link>}
          <span>Page {history.page} of {history.total_pages}</span>
          {history.page < history.total_pages && <Link className="font-semibold text-[#1f5bbd] underline" href={paymentPage(history.page + 1)}>Older payments</Link>}
        </nav>
      )}
    </section>
  );
}

export function TutorEarningsPanel({ earnings }: { earnings: TutorEarnings | null }) {
  return <section id="earnings" aria-labelledby="tutor-earnings-title" className="min-w-0 rounded-3xl border border-[#dce4ef] bg-white p-5 sm:p-8">
    <p className="eyebrow">Your earnings, clearly explained</p>
    <h2 id="tutor-earnings-title" className="mt-2 text-3xl font-semibold tracking-tight">Payments &amp; service activity</h2>
    <p className="mt-3 max-w-3xl text-sm leading-7 text-[#60708a]">See verified sales and your agreed share for each service. Student identities are kept private in this financial summary.</p>
    {!earnings ? <div role="status" className="mt-6 rounded-2xl bg-[#f1f5fb] p-5 text-sm leading-7 text-[#263852]">Your earnings could not be loaded. <Link href="/tutor/dashboard?payments_page=1#earnings" className="font-bold text-[#1f5bbd] underline">Refresh this summary</Link> or contact the academy. Your timetable is still on the Teaching tab.</div> : <>
      <dl className="mt-7 grid grid-cols-2 gap-3 sm:gap-4 xl:grid-cols-4">
        {[["Your total earnings", money(earnings.total)], ["Confirmed paid", money(earnings.paid_out)], ["Awaiting settlement", money(earnings.outstanding)], ["Students who paid", String(earnings.unique_students)]].map(([label, value]) => <div key={label} className="flex min-w-0 flex-col justify-between rounded-2xl bg-[#f1f5fb] p-4 sm:p-5"><dt className="text-sm text-[#60708a]">{label}</dt><dd className="mt-3 break-words text-xl sm:text-2xl font-bold text-[#0b2a5b]">{value}</dd></div>)}
      </dl>
      <div className="mt-5 grid gap-4 lg:grid-cols-3">
        {([["course", "Courses sold"], ["live_class", "Online class bookings"], ["video", "Video requests"]] as const).map(([key, label]) => {
          const category = earnings.categories[key];
          return <article key={key} className="min-w-0 rounded-2xl border border-[#dce4ef] p-5"><h3 className="text-lg font-semibold text-[#0b2a5b]">{label}</h3><dl className="mt-5 grid gap-3 text-sm">{[["Paid services", String(category.count)], ["Students who paid", String(category.students)], ["Gross sales", money(category.gross)], ["Your agreed share", money(category.earned)]].map(([name, value]) => <div key={name} className="flex flex-wrap justify-between gap-x-4 gap-y-1"><dt className="text-[#60708a]">{name}</dt><dd className="font-semibold text-[#263852]">{value}</dd></div>)}</dl>{key === "live_class" && <p className="mt-4 border-t border-[#dce4ef] pt-4 text-sm text-[#60708a]">Completed paid sessions: <strong className="text-[#263852]">{earnings.classes_attended}</strong></p>}</article>;
        })}
      </div>
      <div className="mt-5 flex flex-wrap items-center justify-between gap-3 rounded-2xl border border-[#dce4ef] p-5 text-sm"><p className="text-[#263852]">Payout account: <strong>{earnings.bank_account_mask || "Not configured"}</strong></p><p className="font-semibold text-[#60708a]">{earnings.recipient_verified ? "Account verified" : "Account verification pending"}</p></div>
      <TutorPaymentHistoryPanel history={earnings.payment_history} />
    </>}
  </section>;
}
