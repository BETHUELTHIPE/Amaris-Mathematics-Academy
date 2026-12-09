import { TutorWorkspaceNav, TutorWorkspaceSkipLink } from "@/components/tutor/workspace-navigation";
import { redirect } from "next/navigation";
import { getStudentIdentity } from "@/lib/auth";
import { tutorFetch } from "@/lib/tutor-api";
import { Header } from "@/components/site/header";
import { Footer } from "@/components/site/footer";
import { submitPersonnel } from "./actions";
export const dynamic = "force-dynamic";
export const metadata = {title: "Private tutor personnel forms", robots: {index:false, follow:false}};
type Record = {id:string; reference:string; kind:string; status:string; body:string; version:string|null; submitted_at:string|null; primary_at:string|null; backup_at:string|null; emailed_at:string|null};
const field = "min-h-11 rounded-lg border border-slate-300 p-3";
function Signature() { return <><label className="grid gap-1">Full name<input name="signed_name" required minLength={2} maxLength={160} className={field}/></label><label className="flex items-start gap-2"><input name="consent" type="checkbox" required className="mt-1"/>I confirm that I have reviewed this form and submit it under my verified account.</label><button className="min-h-11 rounded-xl bg-[#0b2a5b] px-4 font-semibold text-white">Submit confirmed form</button></>; }
export default async function PersonnelPage({searchParams}:{searchParams:Promise<{result?:string}>}) {
  const identity=await getStudentIdentity();
  if (!identity) redirect("/tutor/login");
  if (!identity.emailVerified) redirect("/tutor/verify-email");
  const params=await searchParams;
  let rows:Record[]|null=null;
  try { rows=await tutorFetch<Record[]>("/tutor/personnel/"); } catch { /* fail closed */ }
  return <main className="min-h-screen bg-[#f5f7fb]"><TutorWorkspaceSkipLink /><Header/><section id="tutor-workspace" tabIndex={-1} className="scroll-mt-24 bg-[#07152d] px-5 py-8 text-white sm:py-10"><div className="mx-auto max-w-6xl"><p className="text-xs font-bold uppercase tracking-[.18em] text-[#ffcc66]">Private tutor workspace</p><h1 className="mt-3 text-3xl font-semibold sm:text-4xl">Employment and personnel forms</h1><p className="mt-3 max-w-2xl text-sm leading-7 text-white/75">Private employment agreements, leave requests and resignation notices. Submitted records do not automatically cancel lessons or change your tutor status.</p></div></section><section className="mx-auto max-w-6xl space-y-6 px-5 py-7 sm:py-10"><TutorWorkspaceNav current="personnel" />

    {params.result && <p role="status">{params.result==="saved"?"Form saved. Archive and administrator email are processed separately.":"Unable to submit the form. Check the details and try again."}</p>}
    {rows===null ? <p role="alert">Personnel forms unavailable or tutor approval required.</p> : <>
      <h2 className="text-2xl font-semibold">Your agreements and submitted forms</h2>
      {!rows.length && <p>No personnel records yet. An authorized administrator must issue your reviewed employment agreement.</p>}
      {rows.map(row=><article key={row.id} className="min-w-0 space-y-3 rounded-2xl border bg-white p-5"><h3 className="text-lg font-semibold capitalize">{row.kind} — {row.status}</h3><p className="break-all text-sm">{row.reference}</p>
        <p className="whitespace-pre-wrap break-words">{row.body}</p>
        {row.status==="offered" && row.kind==="contract" && <form action={submitPersonnel} className="grid gap-4"><input type="hidden" name="id" value={row.id}/><input type="hidden" name="kind" value="contract"/><input type="hidden" name="version" value={row.version||""}/><Signature/></form>}
        {row.submitted_at && <><a className="font-semibold underline" href={`/api/tutor-personnel/${row.id}`}>Download your PDF</a><p className="text-sm">AWS archive: {row.primary_at?"Verified":"Pending"} · Supabase backup: {row.backup_at?"Verified":"Pending"} · Admin email: {row.emailed_at?"Sent":"Pending"}</p></>}
      </article>)}
      <div className="grid gap-5 md:grid-cols-2">{(["leave","resignation"] as const).map(kind=><form key={kind} action={submitPersonnel} className="grid min-w-0 gap-4 rounded-2xl border bg-white p-5"><h2 className="text-xl font-semibold">{kind==="leave"?"Leave request":"Resignation notice"}</h2><input type="hidden" name="kind" value={kind}/><input type="hidden" name="id" value={crypto.randomUUID()}/><label className="grid gap-1">{kind==="leave"?"Start date":"Requested effective date"}<input type="date" name="start_date" required className={field}/></label>{kind==="leave" && <label className="grid gap-1">End date<input type="date" name="end_date" required className={field}/></label>}<label className="grid gap-1">Request details (avoid sensitive medical information)<textarea name="body" required minLength={5} maxLength={2000} rows={5} className={field}/></label><Signature/></form>)}</div>
    </>}
  </section><Footer/></main>;
}
