import type { TutorHistory } from "@/lib/tutor-api";
import { TutorHistoryChart } from "@/components/tutor/history-chart";

const currency = new Intl.NumberFormat("en-ZA", { style: "currency", currency: "ZAR" });

export function TutorHistoryPanel({ history }: { history?: TutorHistory }) {
  return <section aria-labelledby="tutor-history-title" className="min-w-0 rounded-3xl border border-[#dce4ef] bg-white p-5 sm:p-8">
    <h2 id="tutor-history-title" className="text-2xl font-semibold">Teaching &amp; earnings history</h2>
    {!history ? <p role="status" className="mt-3 text-sm">Historical analytics are temporarily unavailable.</p> : <>
      <p className="mt-3 text-sm leading-7 text-[#60708a]">All-time totals include records beyond the recent booking list. Monthly activity is grouped by South African time. Teaching hours are scheduled hours of completed, payment-verified sessions, not measured Zoom attendance.</p>
      <dl className="mt-5 grid grid-cols-2 gap-3 sm:gap-4 xl:grid-cols-4">
        {[
          ["All-time bookings", history.totals.bookings.toLocaleString("en-ZA")],
          ["Completed paid sessions", history.totals.completed_sessions.toLocaleString("en-ZA")],
          ["Scheduled teaching hours", history.totals.scheduled_teaching_hours.toLocaleString("en-ZA")],
          ["Verified earnings", currency.format(Number(history.totals.earnings))],
        ].map(([label, value]) => <div key={label} className="flex min-w-0 flex-col justify-between rounded-xl bg-[#f1f5fb] p-4"><dt className="text-sm text-[#60708a]">{label}</dt><dd className="mt-2 break-words text-xl font-bold">{value}</dd></div>)}
      </dl>
      <h3 className="mt-7 font-semibold">Monthly verified earnings — last 12 calendar months</h3>
      <TutorHistoryChart monthly={history.monthly} />
      <details className="mt-4">
        <summary className="cursor-pointer font-semibold text-[#1f5bbd]">View monthly activity as a table</summary>
        <div className="mt-3 overflow-x-auto">
          <table className="w-full min-w-[36rem] text-left text-sm">
            <caption className="sr-only">Monthly tutor activity in South African time</caption>
            <thead><tr>{["Month", "Slots", "Bookings", "Completed paid sessions", "Scheduled hours", "Earnings"].map(label => <th key={label} scope="col" className="p-2">{label}</th>)}</tr></thead>
            <tbody>{history.monthly.map(row => <tr key={row.month} className="border-t border-[#dce4ef]"><th scope="row" className="p-2">{row.month}</th><td className="p-2">{row.slots}</td><td className="p-2">{row.bookings}</td><td className="p-2">{row.completed_sessions}</td><td className="p-2">{row.scheduled_teaching_hours}</td><td className="p-2">{currency.format(Number(row.earnings))}</td></tr>)}</tbody>
          </table>
        </div>
      </details>
    </>}
  </section>;
}
