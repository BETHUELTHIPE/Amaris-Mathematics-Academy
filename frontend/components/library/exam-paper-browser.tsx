"use client";

import { useState } from "react";
import type { ExamArchive, ExamSession } from "@/lib/exam-papers";

const link = "inline-flex min-h-11 items-center py-2 font-semibold text-[#1f5bbd] underline-offset-4 hover:underline";
const input = "mt-2 block min-h-12 w-full min-w-0 rounded-xl border border-[#cbd7e7] bg-white px-4 text-sm";
const card = "rounded-2xl border border-[#dce4ef] bg-white p-5";

function Official({ href, label, detail }: { href: string; label: string; detail: string }) {
  return <a href={href} target="_blank" rel="noreferrer" className={link}>{label}<span className="sr-only">: {detail} (opens in a new tab)</span></a>;
}

export function ExamPaperBrowser({ sessions, archives }: { sessions: ExamSession[]; archives: ExamArchive[] }) {
  const [subject, setSubject] = useState("Mathematics");
  const [language, setLanguage] = useState("English");
  const [year, setYear] = useState("");
  const years = [...new Set(sessions.map(session => session.year))];
  const subjects = [...new Set(sessions.flatMap(session => session.papers.map(paper => paper.subject)))].sort().reverse();
  const shown = sessions.filter(session => !year || session.year === Number(year));
  return <section aria-labelledby="exam-papers-heading" className="space-y-4">
    <div>
      <h2 id="exam-papers-heading" className="text-xl font-semibold text-[#0b2a5b]">Official exam archives</h2>
      <p className="mt-1 text-sm text-[#60708a]">Papers open on the examination authority’s website in a new tab. View or save them there.</p>
    </div>
    {sessions.length > 0 && <div className={`grid gap-4 sm:grid-cols-3 ${card}`}>
      <label className="text-sm font-semibold">Subject<select className={input} value={subject} onChange={event => setSubject(event.target.value)}>{subjects.map(value => <option key={value}>{value}</option>)}</select></label>
      <label className="text-sm font-semibold">Language<select className={input} value={language} onChange={event => setLanguage(event.target.value)}><option>English</option><option>Afrikaans</option></select></label>
      <label className="text-sm font-semibold">Year<select className={input} value={year} onChange={event => setYear(event.target.value)}><option value="">All years</option>{years.map(value => <option key={value}>{value}</option>)}</select></label>
    </div>}
    {sessions.length > 0 && <p role="status" className="text-sm text-[#60708a]">{shown.length} exam sitting{shown.length === 1 ? "" : "s"}</p>}
    {shown.map(session => {
      const papers = session.papers.filter(paper => paper.subject === subject && paper.language === language);
      const title = `${session.sitting} ${session.year}`;
      return <article key={title} className={card}>
        <h3 className="font-semibold text-[#0b2a5b]">{title}</h3>
        {session.note && <p className="mt-1 text-sm text-[#60708a]">{session.note}</p>}
        <ul className="mt-2 divide-y divide-[#dce4ef]">{papers.map(paper => <li key={paper.paper} className="flex flex-wrap items-center gap-x-5 py-2">
          <p className="text-sm font-medium text-[#0b2a5b]">{subject} Paper {paper.paper}</p>
          {paper.question && <Official href={paper.question} label="Open question paper" detail={`${subject} Paper ${paper.paper}, ${title}`} />}
          {paper.insert && <Official href={paper.insert} label="Open answer book or addendum" detail={`${subject} Paper ${paper.paper}, ${title}`} />}
          {paper.memo && <Official href={paper.memo} label="Open memorandum" detail={`${subject} Paper ${paper.paper}, ${title}`} />}
        </li>)}</ul>
        <Official href={session.url} label="See the official page" detail={title} />
      </article>;
    })}
    {archives.map(archive => <article key={archive.url} className={card}>
      <p className="text-xs font-semibold text-[#60708a]">{archive.authority}</p>
      <h3 className="mt-2 font-semibold text-[#0b2a5b]">{archive.title}</h3>
      <Official href={archive.url} label="Open official papers" detail={archive.title} />
    </article>)}
  </section>;
}
