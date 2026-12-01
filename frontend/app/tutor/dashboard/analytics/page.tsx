import type { Metadata } from "next";
import Link from "next/link";
import { redirect } from "next/navigation";
import { ArrowLeft, BarChart3, ShieldCheck } from "lucide-react";
import { Footer } from "@/components/site/footer";
import { Header } from "@/components/site/header";
import { TutorAnalyticsDashboard } from "@/components/tutor/analytics-dashboard";
import { getStudentIdentity } from "@/lib/auth";
import { getTutorAnalytics, TutorApiError, type TutorAnalytics } from "@/lib/tutor-api";
import { parseWeeks, WEEK_OPTIONS } from "@/lib/tutor-analytics";

export const dynamic = "force-dynamic";
export const metadata: Metadata = {
  title: "Tutor Analytics — Amaris Mathematics Academy",
  robots: { index: false, follow: false },
};

export default async function TutorAnalyticsPage({
  searchParams,
}: {
  searchParams: Promise<{ weeks?: string | string[] }>;
}) {
  // Authorize the verified identity before starting even a private tutor API fetch.
  const identity = await getStudentIdentity();
  if (!identity) redirect("/tutor/login");
  if (!identity.emailVerified) {
    redirect(`/tutor/verify-email?email=${encodeURIComponent(identity.email)}`);
  }

  const weeks = parseWeeks((await searchParams).weeks);
  let data: TutorAnalytics;
  try {
    data = await getTutorAnalytics(weeks);
  } catch (error) {
    if (error instanceof TutorApiError && error.status === 401 && error.message.includes("Sign in")) {
      redirect("/tutor/login");
    }
    const denied = error instanceof TutorApiError && [401, 403].includes(error.status);
    return (
      <main className="min-h-screen bg-[#f5f7fb]">
        <Header />
        <section className="mx-auto max-w-2xl px-5 py-20">
          <div className="rounded-[2rem] border border-[#dce4ef] bg-white p-9">
            <ShieldCheck className="size-10 text-[#1f5bbd]" />
            <h1 className="mt-5 text-3xl font-semibold">{denied ? "Tutor access requires approval" : "Analytics unavailable"}</h1>
            <p className="mt-4 leading-7 text-[#60708a]">
              {denied
                ? "Your email must be verified and an academy administrator must approve your account as a tutor."
                : "We could not load your analytics. Please try again shortly."}
            </p>
            <div className="mt-7 flex flex-wrap gap-3">
              <Link href="/tutor/dashboard" className="rounded-full bg-[#0b2a5b] px-6 py-3 font-bold text-white">Back to dashboard</Link>
              <Link href="/contact" className="rounded-full border border-[#dce4ef] px-6 py-3 font-bold text-[#1f5bbd]">Contact academy</Link>
            </div>
          </div>
        </section>
        <Footer />
      </main>
    );
  }

  return (
    <main className="min-h-screen bg-[#f5f7fb]">
      <Header />
      <section className="bg-[#07152d] text-white">
        <div className="mx-auto max-w-7xl px-5 py-10 lg:px-8 lg:py-14">
          <Link href="/tutor/dashboard" className="inline-flex min-h-11 items-center gap-2 text-sm font-semibold text-white/80 hover:text-white">
            <ArrowLeft className="size-4" /> Back to tutor dashboard
          </Link>
          <p className="mt-4 text-xs font-bold uppercase tracking-[.18em] text-[#ffcc66]">Private tutor workspace</p>
          <h1 className="mt-3 flex items-center gap-3 text-4xl font-semibold tracking-tight">
            <BarChart3 aria-hidden="true" className="size-8 text-[#ffcc66]" /> Teaching analytics
          </h1>
          <p className="mt-3 max-w-2xl text-sm leading-7 text-white/70">
            Your hours, student progress and class delivery, built from your paid Zoom bookings. Only you can see this page.
          </p>
        </div>
      </section>

      <div className="mx-auto max-w-7xl px-5 py-10 lg:px-8 lg:py-14">
        <nav aria-label="Time range" className="mb-6 flex flex-wrap items-center gap-2">
          <span className="text-sm font-semibold text-[#263852]">Show the last</span>
          {WEEK_OPTIONS.map((option) => (
            <Link
              key={option}
              href={`/tutor/dashboard/analytics?weeks=${option}`}
              aria-current={option === data.weeks ? "page" : undefined}
              className={`inline-flex min-h-11 items-center rounded-full px-4 text-sm font-bold ${
                option === data.weeks ? "bg-[#1f5bbd] text-white" : "border border-[#b7c5d8] bg-white text-[#0b2a5b] hover:bg-[#f1f5fb]"
              }`}
            >
              {option} weeks
            </Link>
          ))}
        </nav>
        <TutorAnalyticsDashboard data={data} />
      </div>
      <Footer />
    </main>
  );
}
