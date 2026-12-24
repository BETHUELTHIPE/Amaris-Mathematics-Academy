"use client";

import { useMemo, useState } from "react";
import Link from "next/link";
import { ArrowUpRight, BookOpen, Clock3, Search } from "lucide-react";
import { courseProgrammes, filterCourses, sorted } from "@/lib/course-search";
import { formatRand, type Course } from "@/lib/courses";

const COURSES_PER_STEP = 24;

export function CourseBrowser({ courses }: { courses: Course[] }) {
  const [query, setQuery] = useState("");
  const [programme, setProgramme] = useState("All");
  const [level, setLevel] = useState("");
  const [shown, setShown] = useState(COURSES_PER_STEP);
  const programmes = useMemo(() => ["All", ...sorted(courses.flatMap(courseProgrammes))], [courses]);
  const levels = useMemo(() => sorted(courses.map((course) => course.level)), [courses]);
  const matches = useMemo(() => filterCourses(courses, { query, programme, level }), [courses, query, programme, level]);
  const visible = matches.slice(0, shown);
  const startAgain = () => setShown(COURSES_PER_STEP);

  return (
    <>
      <div className="flex flex-col gap-4 rounded-2xl border border-[#dce4ef] bg-white p-4 shadow-[0_18px_60px_rgba(7,21,45,.06)] lg:flex-row lg:items-center lg:justify-between">
        <label className="relative block flex-1"><span className="sr-only">Search mathematics courses</span><Search className="absolute left-4 top-1/2 size-4 -translate-y-1/2 text-[#61708a]" /><input value={query} onChange={(e) => { setQuery(e.target.value); startAgain(); }} className="h-12 w-full rounded-xl border border-[#d7e0ec] bg-[#f7f9fc] pl-11 pr-4 text-base outline-none transition focus:border-[#2767d8] focus:ring-4 focus:ring-[#2767d8]/10" placeholder="Search algebra, calculus, Grade 12…" /></label>
        <div className="flex gap-2 overflow-x-auto" role="group" aria-label="Course filters">{programmes.map((item) => <button key={item} aria-pressed={programme === item} onClick={() => { setProgramme(item); startAgain(); }} className={`whitespace-nowrap rounded-full px-4 py-2.5 text-sm font-semibold transition ${programme === item ? "bg-[#0b2a5b] text-white" : "bg-[#edf2f8] text-[#38465e] hover:bg-[#dfe8f3]"}`}>{item}</button>)}</div>
        <label className="shrink-0"><span className="sr-only">Level</span><select value={level} onChange={(e) => { setLevel(e.target.value); startAgain(); }} className="h-12 w-full rounded-xl border border-[#d7e0ec] bg-[#f7f9fc] px-4 text-base lg:w-44"><option value="">All levels</option>{levels.map((item) => <option key={item}>{item}</option>)}</select></label>
      </div>
      {matches.length > 0 && <p role="status" className="mt-6 text-sm font-medium text-[#60708a]">Showing {visible.length} of {matches.length} {matches.length === 1 ? "course" : "courses"}</p>}
      <div className="mt-5 grid gap-5 md:grid-cols-2 xl:grid-cols-3">
        {visible.map((course, index) => (
          <article key={course.slug} className="group flex min-h-[350px] flex-col overflow-hidden rounded-3xl border border-[#dce4ef] bg-white shadow-[0_20px_55px_rgba(7,21,45,.055)] transition hover:-translate-y-1 hover:shadow-[0_24px_70px_rgba(7,21,45,.11)]">
            <div className={`h-2 ${index % 3 === 0 ? "bg-[#2767d8]" : index % 3 === 1 ? "bg-[#ffcc66]" : "bg-[#20a68a]"}`} />
            <div className="flex flex-1 flex-col p-6">
              <div className="flex items-center justify-between gap-3"><span className="rounded-full bg-[#edf3ff] px-3 py-1 text-xs font-bold text-[#1f5bbd]">{course.curriculum}</span><span className="text-sm font-semibold text-[#60708a]">{course.level}</span></div>
              <h2 className="mt-6 text-2xl font-semibold leading-tight tracking-[-0.025em] text-[#0a1b36]">{course.title}</h2>
              <p className="mt-3 text-sm leading-6 text-[#60708a]">{course.description}</p>
              <div className="mt-5 flex gap-4 text-xs font-medium text-[#60708a]"><span className="flex items-center gap-1.5"><BookOpen className="size-4" />{course.lessons} lessons</span><span className="flex items-center gap-1.5"><Clock3 className="size-4" />{course.hours} hours</span></div>
              <div className="mt-auto flex items-end justify-between gap-4 pt-7"><div><span className="text-xs text-[#60708a]">Once-off access</span><p className="text-2xl font-bold text-[#0a1b36]">{formatRand(course.price)}</p></div><Link href={`/courses/${course.slug}`} className="grid size-11 place-items-center rounded-full bg-[#0b2a5b] text-white transition group-hover:bg-[#2767d8]" aria-label={`View ${course.title}`}><ArrowUpRight className="size-5" /></Link></div>
            </div>
          </article>
        ))}
      </div>
      {matches.length > visible.length && <div className="mt-10 text-center"><button type="button" onClick={() => setShown(shown + COURSES_PER_STEP)} className="min-h-12 rounded-full bg-[#0b2a5b] px-7 py-3 font-bold text-white transition hover:bg-[#2767d8]">Show more courses</button></div>}
      {matches.length === 0 && <div className="mt-8 rounded-2xl border border-dashed border-[#bdc9d8] bg-white p-10 text-center"><p className="font-semibold text-[#0a1b36]">No courses match that search.</p><p className="mt-2 text-sm text-[#60708a]">Try a grade, topic or curriculum name.</p></div>}
    </>
  );
}
