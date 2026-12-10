import Link from "next/link";
import { Suspense } from "react";
import { redirect } from "next/navigation";
import { getStudentIdentity } from "@/lib/auth";
import { tutorFetch } from "@/lib/tutor-api";
import { TutorLoading, TutorWorkspace } from "@/components/tutor/workspace";
import { TutorPersonnelForm } from "@/components/tutor/personnel-form";
import { submitPersonnel } from "./actions";
export const dynamic = "force-dynamic";
export const metadata = {title: "Private tutor personnel forms", robots: {index:false, follow:false}};
type Record = {id:string; reference:string; kind:string; status:string; body:string; version:string|null; submitted_at:string|null; primary_at:string|null; backup_at:string|null; emailed_at:string|null};
export default async function PersonnelPage({searchParams}:{searchParams:Promise<{result?:string}>}) {
  const identity=await getStudentIdentity();
  if (!identity) redirect("/tutor/login");
  if (!identity.emailVerified) redirect("/tutor/verify-email");
  const params=await searchParams;
  return <TutorWorkspace><section className="mx-auto max-w-5xl space-y-6 px-5 py-10">
    <Link href="/tutor/dashboard" prefetch={false} className="font-semibold underline">Back to tutor dashboard</Link><h1 className="text-3xl font-semibold text-[#07152d]">Employment and personnel forms</h1>
    <p>Private employment agreements, leave requests and resignation notices. Submitted records do not automatically cancel lessons or change your tutor status.</p>
    {params.result && <p role="status">{params.result==="saved"?"Form saved. Archive and administrator email are processed separately.":"Unable to submit the form. Check the details and try again."}</p>}
    <Suspense fallback={<TutorLoading label="Loading your private personnel forms…" />}><PersonnelContent /></Suspense>
  </section></TutorWorkspace>;
}

async function PersonnelContent() {
  let rows:Record[]|null=null;
  try { rows=await tutorFetch<Record[]>("/tutor/personnel/"); } catch { /* fail closed */ }
  return rows===null ? <p role="alert">Personnel forms unavailable or tutor approval required.</p> : <>
      <h2 className="text-2xl font-semibold">Your agreements and submitted forms</h2>
      {!rows.length && <p>No personnel records yet. An authorized administrator must issue your reviewed employment agreement.</p>}
      {rows.map(row=><article key={row.id} className="min-w-0 space-y-3 rounded-2xl border bg-white p-5"><h3 className="text-lg font-semibold capitalize">{row.kind} — {row.status}</h3><p className="break-all text-sm">{row.reference}</p>
        <p className="whitespace-pre-wrap break-words">{row.body}</p>
        {row.status==="offered" && row.kind==="contract" && <TutorPersonnelForm kind="contract" recordId={row.id} version={row.version ?? undefined} action={submitPersonnel} />}
        {row.submitted_at && <><a className="font-semibold underline" href={`/api/tutor-personnel/${row.id}`}>Download your PDF</a><p className="text-sm">AWS archive: {row.primary_at?"Verified":"Pending"} · Supabase backup: {row.backup_at?"Verified":"Pending"} · Admin email: {row.emailed_at?"Sent":"Pending"}</p></>}
      </article>)}
      <div className="grid gap-5 md:grid-cols-2">
        {(["leave", "resignation"] as const).map(kind =>
          <TutorPersonnelForm key={kind} kind={kind} recordId={crypto.randomUUID()} action={submitPersonnel} />
        )}
      </div>
    </>;
}
