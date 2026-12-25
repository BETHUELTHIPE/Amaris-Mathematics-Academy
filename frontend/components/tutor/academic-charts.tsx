import type { TutorAcademicActivity } from "@/lib/tutor-api";
import { TeachingChart } from "@/components/tutor/teaching-chart";

const days = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];

export function AcademicCharts({ academic }: { academic: TutorAcademicActivity }) {
  const { totals, weekly, topics, individual_progress, missed_weekdays } = academic;
  const observed = (key: "average_score" | "attendance_rate" | "homework_completion") =>
    weekly.flatMap(row => row[key] === null ? [] : [{ label: row.week.slice(5), value: row[key] }]);
  return <div className="mt-5 space-y-4">
    <p className="text-sm text-[#60708a]">Tutor-recorded data. Attendance rate excludes excused and unrecorded sessions; homework completion counts recorded assignments only. {totals.attended + totals.missed + totals.excused} of {totals.eligible_bookings} eligible bookings have attendance recorded. These figures are not verified Zoom attendance.</p>
    {totals.score_change !== null && <p className="text-sm">Change between first and last assessed weeks: {totals.score_change > 0 ? "+" : ""}{totals.score_change} percentage points.</p>}
    <div className="grid gap-4 lg:grid-cols-2">
      {([
        ["Average score over time", "average_score"],
        ["Homework completion", "homework_completion"],
        ["Attendance rate", "attendance_rate"],
      ] as const).map(([title, key]) => <article key={key} className="min-w-0 rounded-2xl border bg-white p-5"><h3 className="font-semibold">{title}</h3>{observed(key).length ? <TeachingChart rows={observed(key)} /> : <p className="mt-3 text-sm">Not recorded</p>}<p className="mt-2 text-xs text-[#60708a]">Weeks without observations are omitted, not counted as zero.</p></article>)}
      <article className="min-w-0 rounded-2xl border bg-white p-5"><h3 className="font-semibold">Score by topic</h3>{topics.length ? <TeachingChart rows={topics.flatMap(row => row.average_score === null ? [] : [{label:row.topic,value:row.average_score}])} /> : <p className="mt-3 text-sm">Not recorded</p>}</article>
      <article className="min-w-0 rounded-2xl border bg-white p-5"><h3 className="font-semibold">Attended and missed</h3>{totals.attended + totals.missed + totals.excused > 0 ? <div className="mt-3 overflow-x-auto"><table className="w-full text-xs sm:text-sm"><thead><tr className="text-right"><th scope="col" className="py-2 pr-1 text-left">Week</th><th scope="col" className="px-1 py-2">Attended</th><th scope="col" className="px-1 py-2">Missed</th><th scope="col" className="py-2 pl-1">Excused</th></tr></thead><tbody>{weekly.map(row => <tr key={row.week} className="border-t text-right tabular-nums"><th scope="row" className="whitespace-nowrap py-2 pr-1 text-left font-medium">{row.week}</th><td className="px-1 py-2">{row.attended}</td><td className="px-1 py-2">{row.missed}</td><td className="py-2 pl-1">{row.excused}</td></tr>)}</tbody></table></div> : <p className="mt-3 text-sm">No attendance observations recorded</p>}</article>
      <article className="min-w-0 rounded-2xl border bg-white p-5"><h3 className="font-semibold">Missed sessions by weekday</h3>{totals.attended + totals.missed > 0 ? <TeachingChart rows={missed_weekdays.map(row => ({ label: days[row.day - 1], value: row.missed }))} /> : <p className="mt-3 text-sm">Not recorded</p>}</article>
    </div>
    <article className="min-w-0 rounded-2xl border bg-white p-5"><h3 className="font-semibold">Individual progress</h3><p className="text-sm text-[#60708a]">Up to three students with the most recorded assessments.</p>{individual_progress.length ? individual_progress.map((student,index) => <div key={index} className="mt-4"><h4 className="font-medium">{student.student}</h4><TeachingChart rows={student.weekly.flatMap(row => row.average_score === null ? [] : [{label:row.week.slice(5),value:row.average_score}])} /></div>) : <p className="mt-3 text-sm">Not recorded</p>}</article>
  </div>;
}
