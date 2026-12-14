"use client";

import { useEffect, useState } from "react";
import { BookOpen, Download, FolderOpen } from "lucide-react";

type Book = { id: string; curriculum: string; level: number; source_grade: number; subject: string; language: string; title: string; publisher: string; license: string; license_url: string; source_url: string; format: "pdf" | "epub"; bytes: number; supplementary: boolean };
const base = "/dashboard/library/textbooks";
const input = "mt-1 block w-full min-w-0 rounded-lg border border-[#b9c9df] bg-white p-2";
const label = "text-sm font-semibold";
const button = "inline-flex min-h-11 items-center justify-center gap-2 rounded-lg bg-[#0b2a5b] px-4 py-2 text-sm font-semibold text-white";
const labels: Record<string,string> = {caps:"CAPS / DBE",ieb:"IEB",ncv:"NC(V)"};

export function CurriculumTextbookShelf() {
  const [books,setBooks] = useState<Book[]>([]);
  const [curriculum,setCurriculum] = useState("caps");
  const [level,setLevel] = useState("10");
  const [subject,setSubject] = useState("mathematics");
  const [language,setLanguage] = useState("all");
  const [format,setFormat] = useState("all");
  const [query,setQuery] = useState("");
  const [loading,setLoading] = useState(true);
  const [error,setError] = useState("");
  useEffect(()=>{
    const controller = new AbortController();
    async function load() {
      try {
        const response = await fetch(base,{cache:"no-store",signal:controller.signal});
        const data = await response.json() as {books?: Book[]; detail?: string};
        if (!response.ok || !Array.isArray(data.books)) throw new Error(data.detail || "The textbook catalogue is unavailable.");
        if (!controller.signal.aborted) setBooks(data.books);
      } catch(e) {
        if (!controller.signal.aborted) setError(e instanceof Error?e.message:"The textbook catalogue is unavailable.");
      } finally { if (!controller.signal.aborted) setLoading(false); }
    }
    void load(); return ()=>controller.abort();
  },[]);
  const matches = books.filter(book=>book.curriculum===curriculum && book.level===Number(level) && book.subject===subject &&
    (language==="all"||book.language===language) && (format==="all"||book.format===format) &&
    (!query.trim()||book.title.toLowerCase().includes(query.trim().toLowerCase())));
  return <section aria-labelledby="open-textbooks" className="space-y-4 rounded-2xl border border-[#dce4ef] bg-white p-4 sm:p-6 text-[#0b2347]">
    <h2 id="open-textbooks" className="flex items-center gap-2 text-xl font-bold"><FolderOpen aria-hidden="true" className="size-6"/> My textbooks</h2>
    <p className="text-sm">Read original open textbooks online or download a copy for offline learning. No AI Tutor purchase required.</p>
    <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
      <label className={label}>Curriculum<select className={input} value={curriculum} onChange={e=>{setCurriculum(e.target.value);setLevel(e.target.value==="ncv"?"2":"10");setSubject("mathematics");}}>{Object.entries(labels).map(([value,name])=><option key={value} value={value}>{name}</option>)}</select></label>
      <label className={label}>{curriculum==="ncv"?"NC(V) level":"Grade"}<select className={input} value={level} onChange={e=>{setLevel(e.target.value);if(curriculum!=="ncv"&&Number(e.target.value)<10)setSubject("mathematics");}}>{(curriculum==="ncv"?[2,3,4]:[7,8,9,10,11,12]).map(n=><option key={n} value={n}>{curriculum==="ncv"?"Level":"Grade"} {n}</option>)}</select></label>
      <label className={label}>Subject<select className={input} value={subject} onChange={e=>setSubject(e.target.value)}><option value="mathematics">Mathematics</option>{(curriculum==="ncv"||Number(level)>=10)&&<option value="mathematical-literacy">Mathematical Literacy</option>}</select></label>
      <label className={label}>Language<select className={input} value={language} onChange={e=>setLanguage(e.target.value)}><option value="all">All languages</option><option value="en">English</option><option value="af">Afrikaans</option></select></label>
      <label className={label}>Format<select className={input} value={format} onChange={e=>setFormat(e.target.value)}><option value="all">PDF and EPUB</option><option value="pdf">PDF</option><option value="epub">EPUB</option></select></label>
      <label className={label}>Find textbook<input className={input} type="search" value={query} maxLength={150} onChange={e=>setQuery(e.target.value)} placeholder="Search title"/></label>
    </div>
    {loading&&<p role="status">Loading textbooks…</p>}
    {error&&<p role="alert">{error}</p>}
    {!loading&&!error&&<><p role="status">{matches.length} textbook file{matches.length===1?"":"s"} in this folder.</p>
    {!matches.length&&<p>No archived learner textbook matches this selection yet. Explore the publisher's original catalogue below.</p>}
    <div className="grid gap-3 xl:grid-cols-2">{matches.map(book=><article key={book.id} className="flex min-w-0 flex-col gap-2 rounded-xl border border-[#dce4ef] p-4">
      <div className="flex items-center gap-2"><BookOpen aria-hidden="true" className="size-6 shrink-0"/><h3 className="break-words font-bold">{book.title}</h3></div>
      <p className="text-sm">{book.publisher} · {book.language==="af"?"Afrikaans":"English"} · {book.format.toUpperCase()} · {(book.bytes/1048576).toFixed(1)} MB</p>
      {book.supplementary&&<p className="text-xs">Supplementary CAPS Grade {book.source_grade} edition; not an official {labels[book.curriculum]} textbook or complete curriculum coverage.</p>}
      <p className="text-xs">Unmodified original. <a className="underline" href={book.license_url} target="_blank" rel="noreferrer">{book.license}</a> · <a className="underline" href={book.source_url} target="_blank" rel="noreferrer">Original publisher edition</a>.</p>
      <div className="mt-auto flex flex-wrap gap-2">{book.format==="pdf"&&<a className={button} href={base+"/"+book.id+"?mode=read"} target="_blank" rel="noreferrer"><BookOpen aria-hidden="true" className="size-4"/>Read online</a>}<a className={button} href={base+"/"+book.id+"?mode=download"}><Download aria-hidden="true" className="size-4"/>Download {book.format.toUpperCase()}</a></div>
    </article>)}</div></>}
    <p className="border-t pt-3 text-xs">Open textbooks remain freely available from <a href="https://www.siyavula.com/read" target="_blank" rel="noreferrer" className="underline">Siyavula's textbook catalogue</a>. Original author and licence notices remain inside the files.</p>
  </section>;
}
