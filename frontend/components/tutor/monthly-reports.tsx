import type { TutorMonthlyReport } from "@/lib/tutor-api";

const money = new Intl.NumberFormat("en-ZA", { style: "currency", currency: "ZAR" });
const monthName = new Intl.DateTimeFormat("en-ZA", { month: "long", year: "numeric", timeZone: "UTC" });

export function TutorMonthlyReportsPanel({ reports }: { reports: TutorMonthlyReport[] | null }) {
  return (
    <section id="monthly-reports" aria-labelledby="monthly-reports-title" className="min-w-0 scroll-mt-8 rounded-3xl border border-[#dce4ef] bg-white p-5 sm:p-8">
      <h2 id="monthly-reports-title" className="text-2xl font-semibold">Monthly financial reports</h2>
      <p className="mt-3 text-sm leading-7 text-[#60708a]">On the 1st of each month we email you a report for the month before. Every report is also kept here.</p>
      {!reports ? (
        <p role="status" className="mt-4 rounded-xl bg-[#f1f5fb] p-4 text-sm">Your monthly reports are currently unavailable. Please try again shortly.</p>
      ) : reports.length === 0 ? (
        <p className="mt-4 rounded-xl bg-[#f1f5fb] p-4 text-sm">No monthly reports yet. Your first one appears after the end of the month.</p>
      ) : (
        <ul className="mt-4 grid gap-3">
          {reports.map((report) => {
            const month = monthName.format(new Date(`${report.month}T00:00:00Z`));
            return (
              <li key={report.id} className="min-w-0 rounded-xl border border-[#dce4ef] p-4 [overflow-wrap:anywhere]">
                <div className="flex flex-wrap items-center justify-between gap-x-4 gap-y-2">
                  <h3 className="font-semibold text-[#0b2a5b]">{month}</h3>
                  <a href={`/api/tutor-reports/${report.id}`} aria-label={`Download the ${month} report as a PDF`} className="inline-flex min-h-11 items-center font-semibold text-[#1f5bbd] underline">Download PDF</a>
                </div>
                <dl className="mt-2 grid gap-3 text-sm sm:grid-cols-3">
                  {[["Earned", report.earned], ["Paid to you", report.paid], ["Owed at month end", report.closing]].map(([label, value]) => (
                    <div key={label}><dt className="text-[#60708a]">{label}</dt><dd className="font-semibold text-[#263852]">{money.format(Number(value))}</dd></div>
                  ))}
                </dl>
              </li>
            );
          })}
        </ul>
      )}
    </section>
  );
}
