import type { Metadata } from "next";
import { SchoolWorkspace } from "@/components/school/workspace";
import { card } from "@/components/school/workspace-styles";
import { getTutors, requireSchool } from "@/lib/school-api";

export const dynamic = "force-dynamic";
export const metadata: Metadata = { title: "Your school’s tutors", robots: { index: false, follow: false } };

export default async function TutorsPage() {
  const school = await requireSchool("/school/tutors");
  const grades = await getTutors().catch(() => null);
  return <SchoolWorkspace school={school} active="tutors" title="Your Amaris tutors"
    description="Each grade gets tutors according to the number of learners on your list. We email you when the list changes.">
    {!grades ? <p role="alert" className={card}>The tutors are not available right now. Refresh this page to try again.</p>
      : !grades.length ? <p className={`${card} leading-7`}>{school.role === "manager"
        ? "Add your learners with their grades first. Tutors are assigned a few minutes later."
        : "Your grades have no tutors yet. They are assigned when learners in your grades are on the list."}</p>
        : <ul className="grid min-w-0 gap-4 md:grid-cols-2">
          {grades.map(({ grade, tutors }) => <li key={grade} className={card}>
            <h2 className="text-xl font-semibold">{grade}</h2>
            {tutors.length ? <ul className="mt-3 divide-y divide-[#e6ecf4]">
              {tutors.map(({ name, number }) => <li key={number} className="flex flex-wrap justify-between gap-x-4 py-3">
                <span className="min-w-0 font-semibold [overflow-wrap:anywhere]">{name}</span>
                <span className="text-sm leading-6 tabular-nums text-[#526781]">{number}</span>
              </li>)}
            </ul> : <p className="mt-3 leading-7 text-[#455775]">We are still finding a tutor for this grade.</p>}
          </li>)}
        </ul>}
  </SchoolWorkspace>;
}
