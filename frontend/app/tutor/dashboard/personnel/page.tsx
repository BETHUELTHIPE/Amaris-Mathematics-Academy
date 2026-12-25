import Link from "next/link";
import { Suspense } from "react";
import { redirect } from "next/navigation";
import { getStudentIdentity } from "@/lib/auth";
import { tutorFetch } from "@/lib/tutor-api";
import { TutorLoading, TutorWorkspace } from "@/components/tutor/workspace";
import { submitPersonnel } from "./actions";
export const dynamic = "force-dynamic";
export const metadata = {title: "Private tutor personnel forms", robots: {index:false, follow:false}};
type Record = {id:string; reference:string; kind:string; status:string; body:string; version:string|null; submitted_at:string|null; primary_at:string|null; backup_at:string|null; emailed_at:string|null};
const field = "min-h-11 rounded-lg border border-slate-300 p-3";
function Signature() { return <><label className="grid gap-1">Full name<input name="signed_name" required minLength={2} maxLength={160} className={field}/></label><label className="flex items-start gap-2"><input name="consent" type="checkbox" required className="mt-1"/>I confirm that I have reviewed this form and submit it under my verified account.</label><button className="min-h-12 rounded-full bg-[#0b2a5b] px-4 font-semibold text-white">Submit confirmed form</button></>; }
export default async function PersonnelPage({searchParams}:{searchParams:Promise<{result?:string}>}) {
  const identity=await getStudentIdentity();
  if (!identity) redirect("/tutor/login");
  if (!identity.emailVerified) redirect("/tutor/verify-email");
  const params=await searchParams;
  return <TutorWorkspace><section className="mx-auto max-w-6xl space-y-5 px-5 py-8">
    <Link href="/tutor/dashboard" prefetch={false} className="inline-flex min-h-11 items-center font-semibold text-[#1f5bbd]">← Tutor dashboard</Link>
    <h1 className="text-3xl font-semibold text-[#07152d]">Employment and personnel forms</h1>
    <p className="max-w-3xl leading-7 text-[#455775]">Private employment agreements, leave requests and resignation notices. Submitted records do not automatically cancel lessons or change your tutor status.</p>
    {params.result && <p role="status">{params.result==="saved"?"Form saved. A safe copy and an email to the academy follow shortly.":"Unable to submit the form. Check the details and try again."}</p>}
    <Suspense fallback={<TutorLoading label="Loading your private personnel forms…" />}><PersonnelContent /></Suspense>
  </section></TutorWorkspace>;
}

async function PersonnelContent() {
  let rows:Record[]|null=null;
  try { rows=await tutorFetch<Record[]>("/tutor/personnel/"); } catch { /* fail closed */ }
  return rows===null ? <p role="alert">Personnel forms unavailable or tutor approval required.</p> : <>
      <h2 className="text-2xl font-semibold">Your agreements and submitted forms</h2>
      {!rows.length && <p className="rounded-2xl border border-[#dce4ef] bg-white p-5 text-sm leading-6 text-[#455775]">No personnel records yet. An authorized administrator must issue your reviewed employment agreement.</p>}
      {rows.map(row=><article key={row.id} className="min-w-0 space-y-3 rounded-2xl border bg-white p-5"><h3 className="text-lg font-semibold capitalize">{row.kind} — {row.status}</h3><p className="break-all text-sm">{row.reference}</p>
        <p className="whitespace-pre-wrap break-words">{row.body}</p>
        {row.status==="offered" && row.kind==="contract" && <form action={submitPersonnel} className="grid gap-4"><input type="hidden" name="id" value={row.id}/><input type="hidden" name="kind" value="contract"/><input type="hidden" name="version" value={row.version||""}/><Signature/></form>}
        {row.submitted_at && <><a className="font-semibold underline" href={`/api/tutor-personnel/${row.id}`}>Download your PDF</a><p className="text-sm">Safe copy: {row.primary_at?"Saved":"Pending"} · Second copy: {row.backup_at?"Saved":"Pending"} · Email to the academy: {row.emailed_at?"Sent":"Pending"}</p></>}
      </article>)}
      <div className="grid gap-5 md:grid-cols-2">{(["leave","resignation"] as const).map(kind=><form key={kind} action={submitPersonnel} className="grid min-w-0 content-start gap-4 rounded-2xl border bg-white p-5 sm:p-7"><h2 className="text-xl font-semibold">{kind==="leave"?"Leave request":"Resignation notice"}</h2><input type="hidden" name="kind" value={kind}/><input type="hidden" name="id" value={crypto.randomUUID()}/><label className="grid gap-1">{kind==="leave"?"Start date":"Requested effective date"}<input type="date" name="start_date" required className={field}/></label>{kind==="leave" && <label className="grid gap-1">End date<input type="date" name="end_date" required className={field}/></label>}<label className="grid gap-1">Request details (avoid sensitive medical information)<textarea name="body" required minLength={5} maxLength={2000} rows={5} className={field}/></label><Signature/></form>)}</div>
    </>;
}
