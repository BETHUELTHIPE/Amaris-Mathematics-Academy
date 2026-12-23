import type { Metadata } from "next";
import Link from "next/link";
import { Suspense } from "react";
import { redirect } from "next/navigation";
import { getStudentIdentity } from "@/lib/auth";
import { getLibrary, LibraryError, type LibraryPage } from "@/lib/library-api";
import { curriculumLabels, type Curriculum } from "@/lib/student-curriculum";
import { TutorLoading, TutorWorkspace } from "@/components/tutor/workspace";
import { LibraryShelf } from "@/components/library/library-shelf";
import { TutorTextbookArchive } from "@/components/library/tutor-textbook-archive";
import { LibraryUpload } from "@/components/library/library-controls";
export const dynamic = "force-dynamic";
export const metadata: Metadata = { title: "Library — Tutor Dashboard", robots: { index: false, follow: false } };
export default async function TutorLibraryPage({ searchParams }: { searchParams: Promise<{ q?: string; resource_type?: string; page?: string }> }) {
  const identity = await getStudentIdentity();
  if (!identity) redirect("/tutor/login");
  if (!identity.emailVerified) redirect(`/tutor/verify-email?email=${encodeURIComponent(identity.email)}`);
  const query = await searchParams;
  return <TutorWorkspace>
    <section className="bg-[#07152d] px-5 py-8 text-white"><div className="mx-auto max-w-6xl"><Link href="/tutor/dashboard" prefetch={false} className="inline-block min-h-11 py-3 text-sm font-semibold text-[#ffcc66]">← Tutor dashboard</Link><h1 className="mt-3 text-3xl font-semibold">Library</h1><p className="mt-3 max-w-2xl text-sm leading-7 text-white/75">Find teaching materials for your assigned grades and levels. Share worksheets and notes with students in the matching curriculum and level.</p></div></section>
    <div className="mx-auto max-w-6xl space-y-7 px-5 py-8"><Suspense fallback={<TutorLoading label="Loading your Library…" />}><LibraryContent query={query} /></Suspense></div>
  </TutorWorkspace>;
}

async function LibraryContent({ query }: { query: { q?: string; resource_type?: string; page?: string } }) {
  let data: LibraryPage | null = null;
  let message = "The Library is temporarily unavailable. Please refresh this page shortly.";
  try { data = await getLibrary("tutor", query); } catch (error) { if (error instanceof LibraryError) message = error.message; }
  if (!data) return <div role="alert" className="rounded-2xl border border-[#f2d28d] bg-[#fff8e7] p-6 text-[#765314]">{message}</div>;
  const scopes = data.teaching_scopes ?? [];
  if (!scopes.length) return <p className="rounded-xl border border-slate-200 bg-white p-5 text-sm text-slate-700">
    No teaching grades or levels are assigned yet. Contact Amaris Admin to set up your Library access.
  </p>;
  return <>
    <section aria-labelledby="teaching-scopes" className="rounded-xl border border-slate-200 bg-white p-5">
      <h2 id="teaching-scopes" className="font-semibold text-[#0b2a5b]">Your approved teaching grades and levels</h2>
      <ul className="mt-3 flex flex-wrap gap-2">
        {scopes.map(({ curriculum, level }) => <li key={curriculum + ":" + level}
          className="rounded-full bg-[#edf3ff] px-3 py-1 text-sm text-[#0b2a5b]">
          {curriculumLabels[curriculum as Curriculum] ?? curriculum} · {level}
        </li>)}
      </ul>
    </section>
    <TutorTextbookArchive books={data.archive_textbooks ?? []} />
    <LibraryUpload teachingScopes={scopes} />
    <LibraryShelf data={data} role="tutor" query={query} />
  </>;
}
