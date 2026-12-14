const sources = [
  {
    title: "Open textbooks",
    publisher: "Siyavula",
    description: "CAPS Mathematics for Grades 7–12 and Mathematical Literacy where available.",
    url: "https://www.siyavula.com/read",
    action: "Browse textbooks",
  },
  {
    title: "CAPS Grade 12 past papers and memorandums",
    publisher: "Department of Basic Education",
    description: "Find Mathematics and Mathematical Literacy question papers and marking guidelines by year and sitting, including November and May/June where listed.",
    url: "https://www.education.gov.za/Examinations/NSCPastExaminationpapers/tabid/593/Default.aspx",
    action: "Browse exam papers and memos",
  },
  {
    title: "NC(V) past papers and memorandums",
    publisher: "South West Gauteng TVET College",
    description: "Browse the college’s available question papers and marking guidelines. This is not a complete archive.",
    url: "https://www.swgc.co.za/ncv/",
    action: "Browse NC(V) exam resources",
  },
] as const;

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

export function OfficialLibrarySources({ examOnly = false }: { examOnly?: boolean } = {}) {
  const visibleSources = examOnly ? sources.filter(source => source.publisher !== "Siyavula") : sources;
  return <section aria-labelledby="official-library-heading" className={examOnly ? "space-y-4" : "mt-8 space-y-4"}>
    <div>
      <h2 id="official-library-heading" className="text-xl font-semibold text-[#0b2a5b]">{examOnly ? "Official exam archives" : "Official learning resources"}</h2>
      <p className="mt-1 text-sm text-[#60708a]">These links open the publisher’s website or PDF in a new tab. View or save the files there.</p>
    </div>
    <div className={examOnly ? "grid gap-4 md:grid-cols-2" : "grid gap-4 lg:grid-cols-3"}>
      {visibleSources.map(source => <article key={source.url} className="min-w-0 rounded-2xl border border-[#dce4ef] bg-white p-5">
        <p className="text-xs font-semibold text-[#60708a]">{source.publisher}</p>
        <h3 className="mt-2 font-semibold text-[#0b2a5b]">{source.title}</h3>
        <p className="mt-2 text-sm leading-6 text-[#60708a]">{source.description}</p>
        <a href={source.url} target="_blank" rel="noreferrer" className={linkStyle}>{source.action}<span className="sr-only"> (opens in a new tab)</span></a>
      </article>)}
    </div>
    <div className="rounded-2xl border border-[#dce4ef] bg-white p-5">
      <h3 className="font-semibold text-[#0b2a5b]">Quick access: CAPS Grade 12 · November 2025</h3>
      <ul className="mt-2 divide-y divide-[#dce4ef]">
        {recent.map(item => <li key={item.paper} className="flex flex-wrap items-center gap-x-5 py-2">
          <p className="text-sm font-medium text-[#0b2a5b]">{item.title}</p>
          <a href={item.paper} target="_blank" rel="noreferrer" className={linkStyle}>Open question paper<span className="sr-only">: {item.title} (opens in a new tab)</span></a>
          <a href={item.memo} target="_blank" rel="noreferrer" className={linkStyle}>Open memorandum<span className="sr-only">: {item.title} (opens in a new tab)</span></a>
        </li>)}
      </ul>
    </div>
  </section>;
}
