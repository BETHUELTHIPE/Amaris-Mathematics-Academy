"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { FolderOpen, BookOpen } from "lucide-react";
import { offersMathematicalLiteracy, schoolScopeDisplay, type SchoolScope } from "@/lib/student-curriculum";

type Topic = { id: string; title: string; release_configured: boolean };
type Identity = { year: number; sitting: string; paper: string; question_number: string; exam_series: string };
type Document = { title: string; locator: string; text: string };
type Question = { pair_id: string; identity: Identity; marks: number; question: Document };
type Collection = { questions: Question[]; total: number; page: number; has_more: boolean; coverage: string };
const endpoint = "/dashboard/exam-preparations/api";
const input = "mt-1 block min-w-0 w-full rounded-lg border border-[#aebed4] bg-white p-2";
const button = "min-h-11 rounded-lg bg-[#0b2a5b] px-4 py-2 font-semibold text-white disabled:opacity-50";
const sittings = [["november","November"],["oct-nov","October/November"],["may-june","May/June"],["may","May"],["june","June"],["feb-march","February/March"],["supplementary","Supplementary"],["february","February"],["march","March"],["april","April"],["other","Other official sitting"]];
const sources: Record<string,string> = {caps:"https://www.education.gov.za/Curriculum/NationalSeniorCertificate(NSC)Examinations/NSCPastExaminationpapers.aspx",ieb:"https://www.ieb.co.za/assessment/high-schools/national-senior-certificate/nsc-past-papers",ncv:"https://www.dhet.gov.za/SitePages/NOLS.aspx"};
async function get<T>(params: URLSearchParams, signal?: AbortSignal): Promise<T> {
  const response = await fetch(endpoint + "?" + params, {cache:"no-store", signal});
  const data: unknown = await response.json();
  if (!response.ok) {
    const detail = data && typeof data === "object" && "detail" in data ? data.detail : null;
    throw new Error(typeof detail === "string" ? detail : "Could not load exam preparations.");
  }
  return data as T;
}
function QuestionCard({ item, query }: { item: Question; query: string }) {
  const [memo, setMemo] = useState<Document | null>(null);
  const [shown, setShown] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  async function reveal() {
    if (memo) { setShown(!shown); return; }
    setBusy(true); setError("");
    try {
      const params = new URLSearchParams(query); params.set("memo", item.pair_id);
      const result = await get<{ pair_id: string; memorandum: Document }>(params);
      if (result.pair_id !== item.pair_id || !result.memorandum) throw new Error("The matching memorandum is not available.");
      setMemo(result.memorandum); setShown(true);
    } catch (e) { setError(e instanceof Error ? e.message : "Could not load the memorandum."); }
    finally { setBusy(false); }
  }
  const id = item.identity;
  return <article className="min-w-0 rounded-xl border border-[#dce4ef] bg-white p-4 space-y-3">
    <h3 className="font-bold">Question {id.question_number} — {id.year} {sittings.find(s => s[0] === id.sitting)?.[1] ?? id.sitting}, Paper {id.paper}</h3>
    <p className="text-sm text-[#455775]">{item.question.title} · {item.question.locator} · {item.marks} marks</p>
    <p className="whitespace-pre-wrap break-words leading-7">{item.question.text}</p>
    <p className="text-sm">Write your answer independently before opening the marking guideline.</p>
    <button type="button" className={button} disabled={busy} onClick={reveal}>{busy ? "Checking memorandum…" : shown ? "Hide memorandum" : "Show corresponding memorandum"}</button>
    {error && <p role="alert">{error}</p>}
    {shown && memo && <section className="rounded-lg bg-[#edf4ff] p-3"><h4 className="font-bold">{memo.title} · {memo.locator}</h4><p className="whitespace-pre-wrap break-words leading-7">{memo.text}</p></section>}
  </article>;
}
export function ExamPreparationPanel({ school }: { school: SchoolScope }) {
  const { curriculum } = school;
  const level = String(school.level);
  const [subject,setSubject] = useState("mathematics");
  const [language,setLanguage] = useState("en");
  const [directory,setDirectory] = useState<{key: string; topics: Topic[]; error: string}>({key:"",topics:[],error:""});
  const [topic,setTopic] = useState("");
  const [year,setYear] = useState("");
  const [sitting,setSitting] = useState("");
  const [paper,setPaper] = useState("");
  const [page,setPage] = useState(1);
  const [collection,setCollection] = useState<{key: string; result: Collection | null; error: string}>({key:"",result:null,error:""});
  const base = new URLSearchParams({curriculum,level,subject,language}).toString();
  const query = new URLSearchParams(base);
  if (topic) query.set("topic",topic);
  if (year) query.set("year",year);
  if (sitting) query.set("sitting",sitting);
  if (paper) query.set("paper",paper);
  query.set("page",String(page));
  const questionQuery = query.toString();
  // Answers are kept with the request they belong to, so a previous selection is never shown as current.
  const topics = directory.key === base ? directory.topics : [];
  const current = collection.key === questionQuery ? collection : null;
  const result = topic ? current?.result ?? null : null;
  const error = topic ? current?.error ?? "" : directory.key === base ? directory.error : "";
  const loading = topic ? !current : directory.key !== base;
  function reset() { setTopic(""); setPage(1); setPaper(""); setYear(""); setSitting(""); }
  useEffect(() => {
    const controller = new AbortController();
    get<{topics:Topic[]}>(new URLSearchParams(base),controller.signal)
      .then(data => setDirectory({key:base,topics:data.topics,error:""}))
      .catch(e => { if (!controller.signal.aborted) setDirectory({key:base,topics:[],error:e.message}); });
    return () => controller.abort();
  },[base]);
  useEffect(() => {
    if (!topic) return;
    const controller = new AbortController();
    get<Collection>(new URLSearchParams(questionQuery),controller.signal)
      .then(data => setCollection({key:questionQuery,result:data,error:""}))
      .catch(e => { if (!controller.signal.aborted) setCollection({key:questionQuery,result:null,error:e.message}); });
    return () => controller.abort();
  },[questionQuery,topic]);
  return <section className="space-y-5 rounded-2xl border border-[#dce4ef] bg-white p-4 text-[#0b2347] sm:p-6">
    <h2 className="flex items-center gap-2 text-xl font-bold"><FolderOpen aria-hidden="true"/> Topic-based past examination questions</h2>
    <p>2015–2025. Questions for {schoolScopeDisplay(school)}. Choose your subject and language. Questions are grouped by what they assess, not by their number in a paper.</p>
    <p><Link href="/dashboard/exam-papers" className="inline-flex min-h-11 items-center font-semibold text-[#1f5bbd] underline">Open full past papers and memos for your {curriculum === "ncv" ? "level" : "grade"}</Link></p>
    <div className="grid gap-3 sm:grid-cols-2">
      <label>Subject<select className={input} value={subject} onChange={e=>{setSubject(e.target.value);reset();}}><option value="mathematics">Mathematics</option>{offersMathematicalLiteracy(school)&&<option value="mathematical-literacy">Mathematical Literacy</option>}</select></label>
      <label>Language<select className={input} value={language} onChange={e=>{setLanguage(e.target.value);reset();}}><option value="en">English</option><option value="af">Afrikaans</option></select></label>
    </div>
    {error && <p role="alert" className="rounded-lg bg-[#fff1ee] p-3">{error}</p>}
    {loading && <p role="status">Checking the verified collection…</p>}
    {!topic && !loading && !error && !topics.length && <p>No reviewed topic directory has been mapped for this selection yet.</p>}
    {!topic && <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">{topics.map(row=><button type="button" key={row.id} onClick={()=>{setTopic(row.id);setPage(1);}} className="min-h-24 min-w-0 rounded-xl border border-[#dce4ef] p-3 text-left hover:bg-[#edf4ff]"><FolderOpen aria-hidden="true" className="mb-2 size-6"/><span className="block break-words font-semibold">{row.title}</span><span className="block text-xs text-[#455775]">{row.release_configured?"Open collection":"Awaiting reviewed exam papers"}</span></button>)}</div>}
    {topic && <div className="space-y-4">
      <button type="button" className="font-semibold underline" onClick={reset}>Back to topic folders</button>
      <h2 className="text-xl font-bold">{topics.find(t=>t.id===topic)?.title ?? topic}</h2>
      <div className="grid gap-3 sm:grid-cols-3">
        <label>Year<select className={input} value={year} onChange={e=>{setYear(e.target.value);setPage(1);}}><option value="">All years</option>{Array.from({length:11},(_,i)=>2025-i).map(y=><option key={y} value={y}>{y}</option>)}</select></label>
        <label>Exam sitting<select className={input} value={sitting} onChange={e=>{setSitting(e.target.value);setPage(1);}}><option value="">All sittings</option>{sittings.map(([value,label])=><option key={value} value={value}>{label}</option>)}</select></label>
        <label>Paper<select className={input} value={paper} onChange={e=>{setPaper(e.target.value);setPage(1);}}><option value="">All papers</option>{(curriculum==="ncv"?["1","2","X","Y"]:["1","2"]).map(p=><option key={p} value={p}>Paper {p}</option>)}</select></label>
      </div>
      {result && <><p role="status">{result.total} verified questions match your filters.</p>{result.questions.length===0&&<p>{result.coverage==="awaiting-reviewed-pairs"?"This topic folder is prepared. Approved questions and memoranda are not yet available.":"No approved questions match these filters."}</p>}{result.questions.map(q=><QuestionCard key={base+topic+q.pair_id} item={q} query={questionQuery}/>)}<div className="flex gap-3"><button type="button" className={button} disabled={loading||page===1} onClick={()=>setPage(p=>p-1)}>Previous</button><button type="button" className={button} disabled={loading||!result.has_more} onClick={()=>setPage(p=>p+1)}>Next</button></div></>}
    </div>}
    <p className="border-t pt-3 text-sm"><BookOpen aria-hidden="true" className="inline size-4 mr-2"/><a href={sources[curriculum]} target="_blank" rel="noreferrer" className="underline font-semibold">Official examination archive</a>. External source reference only; available years and sittings vary.</p>
  </section>;
}
