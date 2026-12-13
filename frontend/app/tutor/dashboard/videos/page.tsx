import type { Metadata } from "next";
import { Suspense } from "react";
import Link from "next/link";
import { redirect } from "next/navigation";
import { getStudentIdentity } from "@/lib/auth";
import { getTutorVideoLibrary, TutorApiError } from "@/lib/tutor-api";
import { TutorLessonVideos } from "@/components/tutor/lesson-videos";
import { TutorLoading, TutorWorkspace } from "@/components/tutor/workspace";

export const dynamic = "force-dynamic";
export const metadata: Metadata = {title: "Lesson videos — Tutor Dashboard", robots: {index: false, follow: false}};

async function VideoContent() {
  let library: Awaited<ReturnType<typeof getTutorVideoLibrary>>;
  try {
    library = await getTutorVideoLibrary();
  } catch (error) {
    const denied = error instanceof TutorApiError && [401, 403].includes(error.status);
    return <p role="alert" className="rounded-2xl border bg-white p-5">{denied
      ? "Tutor access requires academy approval." : "Lesson videos are temporarily unavailable. Please try again."}</p>;
  }
  return <TutorLessonVideos library={library} />;
}

export default async function TutorVideosPage() {
  const identity = await getStudentIdentity();
  if (!identity) redirect("/tutor/login");
  if (!identity.emailVerified) redirect(`/tutor/verify-email?email=${encodeURIComponent(identity.email)}`);
  return <TutorWorkspace><section className="mx-auto max-w-6xl space-y-5 px-5 py-8">
    <Link href="/tutor/dashboard" prefetch={false} className="inline-flex min-h-11 items-center font-semibold text-[#1f5bbd]">← Tutor dashboard</Link>
    <h1 className="text-3xl font-semibold text-[#07152d]">Video workspace</h1>
    <Suspense fallback={<TutorLoading label="Loading your lesson videos…" />}><VideoContent /></Suspense>
  </section></TutorWorkspace>;
}
