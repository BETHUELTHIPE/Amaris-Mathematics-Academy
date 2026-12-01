"use client";

import { useId, useState } from "react";
import { Bar, BarChart, CartesianGrid, Line, LineChart, XAxis, YAxis } from "recharts";
import { CalendarClock, CheckCircle2, Clock3, Percent, Users } from "lucide-react";
import {
  ChartContainer, ChartLegend, ChartLegendContent, ChartTooltip, ChartTooltipContent, type ChartConfig,
} from "@/components/ui/chart";
import type { TutorAnalytics } from "@/lib/tutor-api";
import {
  dayLabel, deliveredCount, deliveryRate, formatHours, formatPercent, hasActivity, monthLabel,
} from "@/lib/tutor-analytics";

const TABS = [
  ["overview", "Overview"],
  ["students", "Student progress"],
  ["attendance", "Attendance"],
  ["hours", "Hours"],
] as const;
type TabKey = (typeof TABS)[number][0];

const sessionsConfig = {
  completed: { label: "Completed", color: "#13715f" },
  awaiting: { label: "Ended, awaiting completion", color: "#1f5bbd" },
  cancelled: { label: "Cancelled after payment", color: "#c2410c" },
} satisfies ChartConfig;
const hoursConfig = { hours: { label: "Hours delivered", color: "#1f5bbd" } } satisfies ChartConfig;
const rateConfig = { rate: { label: "Delivery rate (%)", color: "#13715f" } } satisfies ChartConfig;
const monthlyConfig = { sessions: { label: "Sessions delivered", color: "#1f5bbd" } } satisfies ChartConfig;

const card = "min-w-0 rounded-3xl border border-[#dce4ef] bg-white p-5 sm:p-7";

function Kpi({ icon: Icon, label, value, hint }: { icon: typeof Clock3; label: string; value: string; hint?: string }) {
  return (
    <div className="min-w-0 rounded-2xl bg-[#f1f5fb] p-5">
      <Icon aria-hidden="true" className="size-5 text-[#1f5bbd]" />
      <p className="mt-3 break-words text-3xl font-bold text-[#0b2a5b]">{value}</p>
      <p className="mt-1 text-sm font-semibold text-[#263852]">{label}</p>
      {hint && <p className="mt-1 text-xs leading-5 text-[#60708a]">{hint}</p>}
    </div>
  );
}

function DataTable({ caption, head, rows }: { caption: string; head: string[]; rows: Array<Array<string | number>> }) {
  return (
    <table className="sr-only">
      <caption>{caption}</caption>
      <thead><tr>{head.map((h) => <th key={h} scope="col">{h}</th>)}</tr></thead>
      <tbody>{rows.map((row, i) => <tr key={i}>{row.map((cell, j) => <td key={j}>{cell}</td>)}</tr>)}</tbody>
    </table>
  );
}

function Empty({ children }: { children: React.ReactNode }) {
  return <p role="status" className="rounded-2xl bg-[#f1f5fb] p-5 text-sm leading-7 text-[#263852]">{children}</p>;
}

export function TutorAnalyticsDashboard({ data }: { data: TutorAnalytics }) {
  const [tab, setTab] = useState<TabKey>("overview");
  const [selected, setSelected] = useState<string | null>(data.students[0]?.ref ?? null);
  const baseId = useId();
  const { overview } = data;
  const weeks = data.weekly.map((week) => ({ ...week, label: dayLabel(week.week_start), rate: deliveryRate(week) }));
  const student = data.students.find((s) => s.ref === selected) ?? null;

  return (
    <div>
      <div role="tablist" aria-label="Analytics views" className="flex flex-wrap gap-2">
        {TABS.map(([key, label]) => (
          <button
            key={key}
            role="tab"
            type="button"
            id={`${baseId}-tab-${key}`}
            aria-selected={tab === key}
            aria-controls={`${baseId}-panel-${key}`}
            tabIndex={tab === key ? 0 : -1}
            onClick={() => setTab(key)}
            onKeyDown={(event) => {
              const index = TABS.findIndex(([k]) => k === key);
              const next = event.key === "ArrowRight" ? index + 1 : event.key === "ArrowLeft" ? index - 1 : null;
              if (next === null) return;
              event.preventDefault();
              const target = TABS[(next + TABS.length) % TABS.length][0];
              setTab(target);
              document.getElementById(`${baseId}-tab-${target}`)?.focus();
            }}
            className={`min-h-11 rounded-full px-5 text-sm font-bold ${
              tab === key ? "bg-[#0b2a5b] text-white" : "border border-[#b7c5d8] bg-white text-[#0b2a5b] hover:bg-[#f1f5fb]"
            }`}
          >
            {label}
          </button>
        ))}
      </div>

      <div role="tabpanel" id={`${baseId}-panel-${tab}`} aria-labelledby={`${baseId}-tab-${tab}`} className="mt-6 space-y-6">
        {!hasActivity(data) && tab !== "students" ? (
          <Empty>No paid live classes yet. Once students book and pay for your Zoom sessions, your hours, delivery and student history appear here.</Empty>
        ) : null}

        {tab === "overview" && (
          <>
            <dl className="grid gap-4 sm:grid-cols-2 xl:grid-cols-5">
              <Kpi icon={Clock3} label="Hours delivered" value={formatHours(overview.hours_delivered_total)} hint={`${formatHours(overview.hours_delivered_period)} in the last ${data.weeks} weeks`} />
              <Kpi icon={CheckCircle2} label="Sessions delivered" value={String(overview.sessions_delivered)} hint={`${overview.sessions_completed} completed, ${overview.sessions_awaiting_completion} awaiting completion`} />
              <Kpi icon={Users} label="Active students" value={String(overview.students_active)} hint={`${overview.students_total} paying students in total`} />
              <Kpi icon={Percent} label="Delivery rate" value={formatPercent(overview.delivery_rate)} hint={`${overview.sessions_cancelled} cancelled after payment`} />
              <Kpi icon={CalendarClock} label="Upcoming sessions" value={String(overview.sessions_upcoming)} hint="Paid and confirmed" />
            </dl>
            <section className={card} aria-labelledby={`${baseId}-sessions`}>
              <h2 id={`${baseId}-sessions`} className="text-xl font-semibold text-[#0b2a5b]">Sessions per week</h2>
              <p className="mt-1 text-sm text-[#60708a]">Weeks start on Monday, South Africa Standard Time.</p>
              <figure className="mt-5">
                <ChartContainer config={sessionsConfig} className="h-72 w-full">
                  <BarChart data={weeks} accessibilityLayer>
                    <CartesianGrid vertical={false} />
                    <XAxis dataKey="label" tickLine={false} axisLine={false} interval="preserveStartEnd" />
                    <YAxis allowDecimals={false} tickLine={false} axisLine={false} width={32} />
                    <ChartTooltip content={<ChartTooltipContent />} />
                    <ChartLegend content={<ChartLegendContent />} />
                    <Bar dataKey="completed" stackId="s" fill="var(--color-completed)" />
                    <Bar dataKey="awaiting" stackId="s" fill="var(--color-awaiting)" />
                    <Bar dataKey="cancelled" stackId="s" fill="var(--color-cancelled)" radius={[4, 4, 0, 0]} />
                  </BarChart>
                </ChartContainer>
                <DataTable caption="Sessions per week" head={["Week starting", "Completed", "Awaiting completion", "Cancelled"]} rows={weeks.map((w) => [w.label, w.completed, w.awaiting, w.cancelled])} />
              </figure>
            </section>
          </>
        )}

        {tab === "students" && (
          <section className={card} aria-labelledby={`${baseId}-students`}>
            <h2 id={`${baseId}-students`} className="text-xl font-semibold text-[#0b2a5b]">Student progress</h2>
            <p className="mt-1 text-sm leading-6 text-[#60708a]">Progress is shown as each student&rsquo;s session history, subjects and topics with you. Marks are not recorded here.</p>
            {data.students.length === 0 ? (
              <div className="mt-5"><Empty>No students yet. Students appear after their first paid booking with you.</Empty></div>
            ) : (
              <div className="mt-5 grid gap-6 lg:grid-cols-[minmax(0,3fr)_minmax(0,2fr)]">
                <div className="min-w-0 overflow-x-auto">
                  <table className="w-full min-w-[34rem] text-left text-sm">
                    <caption className="sr-only">Students and their session totals. Select a student to see their history.</caption>
                    <thead className="text-xs uppercase tracking-wide text-[#60708a]">
                      <tr>{["Student", "Delivered", "Upcoming", "Hours", "Last session"].map((h) => <th key={h} scope="col" className="border-b border-[#dce4ef] px-3 py-2">{h}</th>)}</tr>
                    </thead>
                    <tbody>
                      {data.students.map((row) => (
                        <tr key={row.ref} className={row.ref === selected ? "bg-[#edf3ff]" : undefined}>
                          <th scope="row" className="border-b border-[#eef2f8] px-3 py-3 font-semibold">
                            <button type="button" onClick={() => setSelected(row.ref)} aria-pressed={row.ref === selected} className="min-h-11 text-left text-[#0b2a5b] underline-offset-4 hover:underline">{row.name}</button>
                          </th>
                          <td className="border-b border-[#eef2f8] px-3 py-3">{row.sessions_delivered}</td>
                          <td className="border-b border-[#eef2f8] px-3 py-3">{row.sessions_upcoming}</td>
                          <td className="border-b border-[#eef2f8] px-3 py-3">{formatHours(row.hours)}</td>
                          <td className="border-b border-[#eef2f8] px-3 py-3">{row.last_session ? dayLabel(row.last_session) : "\u2014"}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
                {student && (
                  <aside aria-live="polite" className="min-w-0 rounded-2xl border border-[#dce4ef] p-5">
                    <h3 className="text-lg font-semibold text-[#0b2a5b]">{student.name}</h3>
                    <p className="mt-1 text-sm text-[#60708a]">
                      {student.sessions_delivered} delivered &middot; {student.sessions_upcoming} upcoming &middot; {student.sessions_cancelled} cancelled
                    </p>
                    <p className="mt-1 text-sm text-[#60708a]">
                      With you since {student.first_session ? dayLabel(student.first_session) : "\u2014"}
                      {student.subjects.length ? ` \u00b7 ${student.subjects.join(", ")}` : ""}
                    </p>
                    <figure className="mt-4">
                      <ChartContainer config={monthlyConfig} className="h-44 w-full">
                        <BarChart data={student.monthly_sessions.map((m) => ({ ...m, label: monthLabel(m.month) }))} accessibilityLayer>
                          <CartesianGrid vertical={false} />
                          <XAxis dataKey="label" tickLine={false} axisLine={false} />
                          <YAxis allowDecimals={false} tickLine={false} axisLine={false} width={28} />
                          <ChartTooltip content={<ChartTooltipContent />} />
                          <Bar dataKey="sessions" fill="var(--color-sessions)" radius={[4, 4, 0, 0]} />
                        </BarChart>
                      </ChartContainer>
                      <DataTable caption={`${student.name}: sessions per month`} head={["Month", "Sessions"]} rows={student.monthly_sessions.map((m) => [monthLabel(m.month), m.sessions])} />
                    </figure>
                    {student.recent_topics.length > 0 && (
                      <div className="mt-4">
                        <p className="text-sm font-semibold text-[#263852]">Recent topics</p>
                        <ul className="mt-2 list-disc space-y-1 pl-5 text-sm text-[#263852]">
                          {student.recent_topics.map((topic) => <li key={topic}>{topic}</li>)}
                        </ul>
                      </div>
                    )}
                  </aside>
                )}
              </div>
            )}
          </section>
        )}

        {tab === "attendance" && (
          <>
            <dl className="grid gap-4 sm:grid-cols-3">
              <Kpi icon={Percent} label="Delivery rate" value={formatPercent(overview.delivery_rate)} hint="Delivered sessions out of delivered plus cancelled after payment" />
              <Kpi icon={CheckCircle2} label="Completed" value={String(overview.sessions_completed)} hint="Marked completed by the academy" />
              <Kpi icon={CalendarClock} label="Awaiting completion" value={String(overview.sessions_awaiting_completion)} hint="Ended, not yet marked completed" />
            </dl>
            <section className={card} aria-labelledby={`${baseId}-attendance`}>
              <h2 id={`${baseId}-attendance`} className="text-xl font-semibold text-[#0b2a5b]">Weekly delivery rate</h2>
              <p className="mt-2 rounded-2xl bg-[#edf3ff] p-4 text-sm leading-6 text-[#263852]">{data.note}</p>
              <figure className="mt-5">
                <ChartContainer config={rateConfig} className="h-72 w-full">
                  <LineChart data={weeks} accessibilityLayer>
                    <CartesianGrid vertical={false} />
                    <XAxis dataKey="label" tickLine={false} axisLine={false} interval="preserveStartEnd" />
                    <YAxis domain={[0, 100]} unit="%" tickLine={false} axisLine={false} width={44} />
                    <ChartTooltip content={<ChartTooltipContent />} />
                    <Line dataKey="rate" type="monotone" stroke="var(--color-rate)" strokeWidth={3} dot connectNulls={false} />
                  </LineChart>
                </ChartContainer>
                <DataTable caption="Weekly delivery rate" head={["Week starting", "Delivered", "Cancelled", "Delivery rate"]} rows={weeks.map((w) => [w.label, deliveredCount(w), w.cancelled, formatPercent(w.rate)])} />
              </figure>
              <p className="mt-3 text-xs text-[#60708a]">Weeks with no paid sessions show a gap.</p>
            </section>
          </>
        )}

        {tab === "hours" && (
          <>
            <dl className="grid gap-4 sm:grid-cols-3">
              <Kpi icon={Clock3} label="Hours delivered (all time)" value={formatHours(overview.hours_delivered_total)} />
              <Kpi icon={Clock3} label={`Last ${data.weeks} weeks`} value={formatHours(overview.hours_delivered_period)} />
              <Kpi icon={Clock3} label="Average session" value={formatHours(overview.average_session_hours)} />
            </dl>
            <section className={card} aria-labelledby={`${baseId}-hours`}>
              <h2 id={`${baseId}-hours`} className="text-xl font-semibold text-[#0b2a5b]">Hours per week</h2>
              <figure className="mt-5">
                <ChartContainer config={hoursConfig} className="h-72 w-full">
                  <BarChart data={weeks} accessibilityLayer>
                    <CartesianGrid vertical={false} />
                    <XAxis dataKey="label" tickLine={false} axisLine={false} interval="preserveStartEnd" />
                    <YAxis tickLine={false} axisLine={false} width={36} />
                    <ChartTooltip content={<ChartTooltipContent />} />
                    <Bar dataKey="hours" fill="var(--color-hours)" radius={[4, 4, 0, 0]} />
                  </BarChart>
                </ChartContainer>
                <DataTable caption="Hours delivered per week" head={["Week starting", "Hours"]} rows={weeks.map((w) => [w.label, formatHours(w.hours)])} />
              </figure>
            </section>
            <div className="grid gap-6 lg:grid-cols-2">
              {([["By subject", data.hours_by_subject], ["By grade level", data.hours_by_level]] as const).map(([title, rows]) => (
                <section key={title} className={card} aria-label={`Hours ${title.toLowerCase()}`}>
                  <h2 className="text-xl font-semibold text-[#0b2a5b]">{title}</h2>
                  {rows.length === 0 ? (
                    <div className="mt-4"><Empty>No delivered sessions yet.</Empty></div>
                  ) : (
                    <figure className="mt-4">
                      <ChartContainer config={hoursConfig} className="w-full" style={{ height: Math.max(160, rows.length * 44 + 40) }}>
                        <BarChart data={rows} layout="vertical" accessibilityLayer margin={{ left: 8 }}>
                          <CartesianGrid horizontal={false} />
                          <XAxis type="number" tickLine={false} axisLine={false} />
                          <YAxis type="category" dataKey="label" tickLine={false} axisLine={false} width={120} />
                          <ChartTooltip content={<ChartTooltipContent />} />
                          <Bar dataKey="hours" fill="var(--color-hours)" radius={[0, 4, 4, 0]} />
                        </BarChart>
                      </ChartContainer>
                      <DataTable caption={`Hours ${title.toLowerCase()}`} head={["Category", "Hours"]} rows={rows.map((r) => [r.label, formatHours(r.hours)])} />
                    </figure>
                  )}
                </section>
              ))}
            </div>
          </>
        )}
      </div>
    </div>
  );
}
