import type { Metadata } from "next";
import Link from "next/link";
import { removeLearnerAction } from "@/app/school/actions";
import { SchoolWorkspace } from "@/components/school/workspace";
import { card, secondary } from "@/components/school/workspace-styles";
import { getLearner, requireSchool, SchoolApiError } from "@/lib/school-api";

export const dynamic = "force-dynamic";
export const metadata: Metadata = { title: "A learner’s progress", robots: { index: false, follow: false } };

export default async function LearnerPage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  const school = await requireSchool("/school");
  let problem = "This learner does not share their progress with your school.";
  let found = null;
  if (/^\d{1,12}$/.test(id)) {
    try { found = await getLearner(id); } catch (error) { if (error instanceof SchoolApiError) problem = error.message; }
  }
  const back = <Link href="/school" prefetch={false} className="inline-flex min-h-11 w-fit items-center font-semibold text-[#1f5bbd] hover:underline">← All learners</Link>;
  if (!found) return <SchoolWorkspace school={school} active="learners" title="Learner" error={problem}>{back}</SchoolWorkspace>;

  const { learner, classes, courses } = found;
  return <SchoolWorkspace school={school} active="learners" title={learner.name}
    description={[`${learner.level} ${learner.curriculum}`.trim(), learner.class_name && `Class ${learner.class_name}`, learner.student_number].filter(Boolean).join(" · ")}>
    {back}
    <section aria-labelledby="live-classes" className={card}>
      <h2 id="live-classes" className="text-xl font-semibold">Live classes</h2>
      {classes.length ? <ul className="mt-3 divide-y divide-[#e6ecf4]">
        {classes.map((row, index) => <li key={index} className="grid min-w-0 gap-1 py-3 sm:grid-cols-[minmax(0,1fr)_auto] sm:items-center sm:gap-5">
          <div className="min-w-0 [overflow-wrap:anywhere]"><p className="font-semibold">{row.topic}</p><p className="text-sm text-[#526781]">{row.at}, with {row.tutor}</p></div>
          <p className="text-sm font-semibold tabular-nums">{row.coming ? "Still to come"
            : [row.attendance, row.homework && `Homework ${row.homework.toLowerCase()}`, row.score === null ? "" : `Mark ${row.score}%`].filter(Boolean).join(" · ") || "Not marked yet"}</p>
        </li>)}
      </ul> : <p className="mt-2 text-[#455775]">No live classes yet.</p>}
    </section>
    <section aria-labelledby="courses" className={card}>
      <h2 id="courses" className="text-xl font-semibold">Courses</h2>
      {courses.length ? <ul className="mt-3 grid gap-4">
        {courses.map(({ title, progress }) => <li key={title} className="min-w-0">
          <p className="flex justify-between gap-4 font-semibold [overflow-wrap:anywhere]"><span>{title}</span><span className="tabular-nums">{progress}%</span></p>
          <span aria-hidden="true" className="mt-2 block h-3 overflow-hidden rounded-full bg-[#e3ebf6]"><span className="block h-full bg-[#2f6fd0]" style={{ width: `${progress}%` }} /></span>
        </li>)}
      </ul> : <p className="mt-2 text-[#455775]">No courses yet.</p>}
    </section>
    {school.role === "manager" && <section aria-labelledby="remove" className={card}>
      <h2 id="remove" className="text-xl font-semibold">Did this learner leave your school?</h2>
      <p className="mt-2 text-sm leading-6 text-[#455775]">Take them off your list. They keep their own Amaris account and everything in it.</p>
      <form action={removeLearnerAction} className="mt-4"><input type="hidden" name="learner" value={learner.id} /><button className={secondary}>Remove from our school</button></form>
    </section>}
  </SchoolWorkspace>;
}
