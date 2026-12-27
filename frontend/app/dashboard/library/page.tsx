import type { Metadata } from "next";
import { Suspense } from "react";
import { requireVerifiedStudent } from "@/lib/auth";
import { getStudentCurriculum, getTeaching } from "@/lib/student-api";
import { StudentCurriculumContext } from "@/components/site/student-curriculum-context";
import { getLibrary, type LibraryPage } from "@/lib/library-api";
import { StudentDashboardShell } from "@/components/site/student-dashboard-shell";
import { OfficialLibrarySources } from "@/components/library/official-library-sources";
import { CurriculumTextbookShelf } from "@/components/library/curriculum-textbook-shelf";
import { LibraryShelf } from "@/components/library/library-shelf";

export const dynamic = "force-dynamic";
export const metadata: Metadata = { title: "Library — Student Dashboard", robots: { index: false, follow: false } };
type LibraryQuery = { q?: string; resource_type?: string; page?: string };

function LibrarySkeleton() {
  return <div className="space-y-4" role="status" aria-label="Loading your library">
    <div aria-hidden="true" className="min-h-28 rounded-2xl border border-[#dce4ef] bg-white p-5">
      <div className="h-4 w-28 rounded bg-[#e9eff7]" />
      <div className="mt-4 h-11 rounded-xl bg-[#f0f4fa]" />
    </div>
    <div aria-hidden="true" className="grid gap-4 xl:grid-cols-2">
      <div className="min-h-44 rounded-2xl border border-[#dce4ef] bg-white" />
      <div className="min-h-44 rounded-2xl border border-[#dce4ef] bg-white" />
    </div>
    <span className="sr-only">Loading your textbooks and worksheets</span>
  </div>;
}

async function StudentLibraryContent({ query }: { query: LibraryQuery }) {
  let data: LibraryPage | null = null;
  try { data = await getLibrary("student", query); } catch { /* Keep the page usable on a transient failure. */ }
  return data ? <LibraryShelf data={data} role="student" query={query} />
    : <div role="alert" className="rounded-2xl border border-[#f2d28d] bg-[#fff8e7] p-6 text-[#765314]">The Library is temporarily unavailable. Please refresh this page shortly.</div>;
}

export default async function StudentLibraryPage({ searchParams }: { searchParams: Promise<LibraryQuery> }) {
  await requireVerifiedStudent("/dashboard/library");
  const [query, scope, teaching] = await Promise.all([searchParams, getStudentCurriculum().catch(() => undefined), getTeaching()]);
  return <StudentDashboardShell active="library" title="Library" description="Find textbooks, past exam papers, memorandums and study documents.">
    <StudentCurriculumContext scope={scope} teaching={teaching} page="/dashboard/library" />
    {scope && <div className="space-y-6"><CurriculumTextbookShelf scope={scope} /><Suspense fallback={<LibrarySkeleton />}>
      <StudentLibraryContent query={query} />
    </Suspense>
    <OfficialLibrarySources scope={scope} /></div>}
  </StudentDashboardShell>;
}
