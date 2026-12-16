import { curriculumDisplay, type StudentCurriculum } from "@/lib/student-curriculum";

const recent = [
  {
    title: "Mathematics Paper 1 · English",
    paper: "https://www.education.gov.za/LinkClick.aspx?fileticket=JM4biRg1OIk%3D&mid=14845&portalid=0&tabid=5742",
    memo: "https://www.education.gov.za/LinkClick.aspx?fileticket=lMX4KlIrUCs%3D&mid=14845&portalid=0&tabid=5742",
  },
  {
    title: "Mathematical Literacy Paper 1 · English",
    paper: "https://www.education.gov.za/Portals/0/CD/2025%20Nov%20QP/Non-Languages%20Nov%202025%20PDF/Mathematical%20Literacy/P1/Mathematical%20Literacy%20P1%20Nov%202025%20Eng.pdf",
    memo: "https://www.education.gov.za/LinkClick.aspx?fileticket=yfBLrkeMk2o%3D&mid=14844&portalid=0&tabid=5742",
  },
] as const;

const linkStyle = "inline-flex min-h-11 items-center py-2 font-semibold text-[#1f5bbd] underline-offset-4 hover:underline";

export function OfficialLibrarySources({ scope, examOnly = false }: { scope: StudentCurriculum; examOnly?: boolean }) {
  const grade = scope.curriculum === "caps" ? /^Grade (7|8|9|10|11|12)$/.exec(scope.academic_level)?.[1] : null;
  const isCapsMatric = grade === "12";
  if (!isCapsMatric && (examOnly || !grade)) return <p className="rounded-2xl border border-[#dce4ef] bg-white p-5 text-sm text-[#465e7d]">No verified external {examOnly ? "exam papers or memos" : "learning resources"} are linked for {curriculumDisplay(scope)} yet.</p>;
  return <section aria-labelledby="official-library-heading" className={examOnly ? "space-y-4" : "mt-8 space-y-4"}>
    <div>
      <h2 id="official-library-heading" className="text-xl font-semibold text-[#0b2a5b]">{examOnly ? "Official exam archives" : "Official learning resources"}</h2>
      <p className="mt-1 text-sm text-[#60708a]">These links open the publisher’s website or PDF in a new tab. View or save the files there.</p>
    </div>
    {!examOnly && grade && <article className="rounded-2xl border border-[#dce4ef] bg-white p-5">
      <p className="text-xs font-semibold text-[#60708a]">Siyavula</p>
      <h3 className="mt-2 font-semibold text-[#0b2a5b]">CAPS Grade {grade} Mathematics</h3>
      <a href={`https://www.siyavula.com/read/za/mathematics/grade-${grade}`} target="_blank" rel="noreferrer" className={linkStyle}>Open Grade {grade} textbook<span className="sr-only"> (opens in a new tab)</span></a>
    </article>}
    {isCapsMatric &&     <div className="rounded-2xl border border-[#dce4ef] bg-white p-5">
      <h3 className="font-semibold text-[#0b2a5b]">Quick access: CAPS Grade 12 · November 2025</h3>
      <ul className="mt-2 divide-y divide-[#dce4ef]">
        {recent.map(item => <li key={item.paper} className="flex flex-wrap items-center gap-x-5 py-2">
          <p className="text-sm font-medium text-[#0b2a5b]">{item.title}</p>
          <a href={item.paper} target="_blank" rel="noreferrer" className={linkStyle}>Open question paper<span className="sr-only">: {item.title} (opens in a new tab)</span></a>
          <a href={item.memo} target="_blank" rel="noreferrer" className={linkStyle}>Open memorandum<span className="sr-only">: {item.title} (opens in a new tab)</span></a>
        </li>)}
      </ul>
    </div>}
  </section>;
}
