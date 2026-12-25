import type { ReactNode } from "react";
import type { TutorTeachingActivity, TutorAcademicActivity } from "@/lib/tutor-api";
import { TeachingChart } from "@/components/tutor/teaching-chart";
import { AcademicCharts } from "@/components/tutor/academic-charts";

function Panel({ title, detail, children }: { title: string; detail: string; children?: ReactNode }) {
  return <article className="min-w-0 rounded-2xl border border-[#dce4ef] bg-white p-5">
    <h3 className="font-semibold text-[#0b2a5b]">{title}</h3>
    <p className="mt-1 text-sm text-[#60708a]">{detail}</p>
    {children}
  </article>;
}

function Missing({ title, detail }: { title: string; detail: string }) {
  return <Panel title={title} detail={detail}><p className="mt-5 rounded-xl bg-[#f1f5fb] p-4 text-sm text-[#53647b]">Not recorded in the current teaching data.</p></Panel>;
}

export function TutorTeachingDashboard({ activity, academic, mode = "teaching" }: { activity?: TutorTeachingActivity; academic?: TutorAcademicActivity; mode?: "teaching" | "performance" }) {
  const students = academic?.students ?? activity?.students.map(row => ({...row, average_score: null, change: null})) ?? [];
  const studentRows = academic?.student_rows ?? activity?.student_rows ?? 0;
  return <section aria-labelledby={`tutor-${mode}-title`} className="min-w-0 rounded-3xl border border-[#dce4ef] bg-[#f5f7fb] p-4 sm:p-8">
    <h2 id={`tutor-${mode}-title`} className="text-3xl font-semibold tracking-tight">{mode === "teaching" ? "Teaching activity" : "Student performance"}</h2>
    {!activity ? <p role="status" className="mt-3">Teaching analytics are temporarily unavailable.</p> : <>
      <p className="mt-2 text-sm text-[#60708a]">Last eight calendar weeks · {activity.start} to {activity.as_of} · South African time. Current week is partial.</p>
      <dl className="mt-6 grid grid-cols-2 gap-3 xl:grid-cols-4">
        {(mode === "teaching" ? [
          ["Sessions taught", String(activity.sessions)],
          ["Active students", String(activity.active_students)],
          ["Scheduled teaching hours", String(activity.hours)],
          ["Weekly target", "28 hrs"],
        ] : [["Average score", academic?.totals.average_score == null ? "Not recorded" : `${academic.totals.average_score}%`], ["Attendance rate", academic?.totals.attendance_rate == null ? "Not recorded" : `${academic.totals.attendance_rate}%`]]).map(([label, value]) => <div key={label} className="flex min-w-0 flex-col justify-between rounded-2xl border border-[#dce4ef] bg-white p-4 sm:p-5"><dt className="text-sm text-[#60708a]">{label}</dt><dd className="mt-3 break-words text-2xl font-bold text-[#0b2a5b]">{value}</dd></div>)}
      </dl>
      <p className="mt-3 text-xs leading-6 text-[#60708a]">Sessions and active students are based on completed, gateway-verified bookings. Scheduled hours are not measured Zoom attendance.</p>
      {mode === "teaching" ? <>
      <div className="mt-6 grid gap-4 lg:grid-cols-2">
        <Panel title="Sessions per week" detail="Completed paid teaching sessions"><TeachingChart rows={activity.weekly.map(row => ({ label: row.week.slice(5), value: row.sessions }))} /></Panel>
        <Panel title="Sessions by topic" detail="Share of completed teaching sessions">
          {activity.topics.length ? <div className="mt-4 space-y-3">{activity.topics.map(row => <div key={row.topic}><div className="flex flex-wrap justify-between gap-2 text-sm"><span className="break-all">{row.topic}</span><span>{row.sessions} ({activity.sessions ? Math.round(row.sessions / activity.sessions * 100) : 0}%)</span></div><div aria-hidden="true" className="mt-1 h-2 rounded bg-[#e0e8f2]"><div className="h-2 rounded bg-[#1f5bbd]" style={{ width: `${activity.sessions ? row.sessions / activity.sessions * 100 : 0}%` }} /></div></div>)}</div> : <p className="mt-4 text-sm">No completed sessions in this period.</p>}
        </Panel>
        <Panel title="Teaching hours per week" detail="Scheduled hours of completed sessions; reference target: 28 hours per week"><TeachingChart target={28} rows={activity.weekly.map(row => ({ label: row.week.slice(5), value: row.hours }))} /></Panel>
        <Panel title="Hours by topic" detail="Total scheduled teaching hours over eight weeks"><div className="mt-4 space-y-2">{activity.topics.map(row => <div key={row.topic} className="flex flex-wrap justify-between gap-2 border-b border-[#dce4ef] pb-2 text-sm"><span className="break-all">{row.topic}</span><strong>{row.hours} h</strong></div>)}</div>{!activity.topics.length && <p className="mt-4 text-sm">No completed sessions in this period.</p>}</Panel>
      </div>
      </> : <>
{academic ? <AcademicCharts academic={academic} /> : <div className="mt-6 grid gap-4 lg:grid-cols-2">
        <Missing title="Average score over time" detail="All students, per week" />
        <Missing title="Score by topic" detail="Where students are strongest and weakest" />
        <Missing title="Individual progress" detail="Student scores by week" />
        <Missing title="Homework completion" detail="Percentage of assigned work handed in" />
      </div>}
      <div className="mt-4"><Panel title="Students" detail={`Showing ${students.length} of ${studentRows} student/course rows`}>
        <div role="region" aria-label="Student list" tabIndex={0} className="mt-4 overflow-x-auto"><table className="w-full min-w-[32rem] text-left text-sm"><thead><tr>{["Student", "Course", "Sessions", "Average score", "Change"].map(label => <th key={label} scope="col" className="p-2">{label}</th>)}</tr></thead><tbody>{students.map((row, index) => <tr key={index} className="border-t border-[#dce4ef]"><th scope="row" className="p-2 font-medium">{row.student}</th><td className="p-2">{row.course}</td><td className="p-2">{row.sessions}</td><td className="p-2">{row.average_score == null ? "Not recorded" : `${row.average_score}%`}</td><td className="p-2">{row.change == null ? "—" : `${row.change > 0 ? "+" : ""}${row.change} pts`}</td></tr>)}</tbody></table></div>
        {!students.length && <p className="mt-3 text-sm">No active students in this period.</p>}
      </Panel></div>
      {!academic && <div className="mt-4 grid gap-4 lg:grid-cols-2">
        <Missing title="Attended and missed" detail="Sessions per week — requires actual attendance records" />
        <Missing title="Attendance rate" detail="Percentage of booked sessions attended" />
        <Missing title="Missed sessions by weekday" detail="Total over eight weeks" />
      </div>}
      </>}
    </>}
  </section>;
}
