import type { Metadata } from "next";
import Link from "next/link";
import {
  ArrowRight,
  BookOpen,
  CheckCircle2,
  LayoutDashboard,
  UserRound,
} from "lucide-react";
import { requireVerifiedStudent } from "@/lib/auth";
import { Header } from "@/components/site/header";
import { Footer } from "@/components/site/footer";
import { courses } from "@/lib/courses";
import { getStudentCourses } from "@/lib/student-api";

export const dynamic = "force-dynamic";
export const metadata: Metadata = {
  title: "Student Dashboard",
  robots: { index: false, follow: false },
};

export default async function DashboardPage() {
  const user = await requireVerifiedStudent("/dashboard");
  const firstName = user.firstName;
  const recommended = courses.slice(0, 2);

  let enrolledCourses: Awaited<ReturnType<typeof getStudentCourses>> = [];
  let courseServiceAvailable = true;
  try {
    enrolledCourses = await getStudentCourses();
  } catch {
    courseServiceAvailable = false;
  }

  const lessonsStarted = enrolledCourses.filter((item) => item.resume.last_lesson).length;
  const activeCourses = enrolledCourses.filter((item) => item.resume.enrollment_status === "active").length;
  const completedCourses = enrolledCourses.filter((item) => item.resume.enrollment_status === "completed").length;

  return <main className="min-h-screen bg-[#f5f7fb]">
    <Header />
    <section className="border-b border-[#dce4ef] bg-white">
      <div className="mx-auto flex max-w-7xl min-w-0 flex-col justify-between gap-6 px-5 py-10 sm:flex-row sm:items-end lg:px-8">
        <div className="min-w-0">
          <p className="eyebrow">Student dashboard</p>
          <h1 className="mt-3 break-words text-4xl font-semibold tracking-[-.045em] sm:text-5xl">Welcome, {firstName}.</h1>
          <p className="mt-3 text-[#60708a]">Your next mathematics step will always be clear here.</p>
        </div>
        <div className="inline-flex max-w-full items-center gap-2 self-start rounded-2xl bg-[#daf5ec] px-4 py-2 text-sm font-semibold text-[#13715f] sm:self-auto">
          <CheckCircle2 className="size-4 shrink-0" aria-hidden="true" />
          Email verified · profile active
        </div>
      </div>
    </section>

    <section className="mx-auto grid max-w-7xl gap-7 px-5 py-10 lg:grid-cols-[240px_minmax(0,1fr)] lg:px-8">
      <aside className="h-fit rounded-2xl border border-[#dce4ef] bg-white p-3">
        <nav className="grid gap-1" aria-label="Dashboard navigation">
          {[
            { icon: LayoutDashboard, label: "Overview", href: "#overview" },
            { icon: BookOpen, label: "My courses", href: "#my-courses" },
            { icon: ArrowRight, label: "Browse courses", href: "/courses" },
            { icon: UserRound, label: "Password & security", href: "/reset-password" },
          ].map(({ icon: Icon, label, href }) => <Link key={href} href={href} className="flex min-h-11 items-center gap-3 rounded-xl px-4 py-3 text-sm font-semibold text-[#60708a] hover:bg-[#edf3ff] focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[#1f5bbd]"><Icon className="size-4 shrink-0" aria-hidden="true" />{label}</Link>)}
        </nav>
      </aside>

      <div className="min-w-0">
        <div id="overview" className="grid scroll-mt-24 gap-4 sm:grid-cols-3">
          {[
            ["Active courses", String(activeCourses)],
            ["Lessons started", String(lessonsStarted)],
            ["Completed courses", String(completedCourses)],
          ].map(([label, value]) => <div key={label} className="rounded-2xl border border-[#dce4ef] bg-white p-6">
            <p className="text-sm text-[#60708a]">{label}</p>
            <p className="mt-3 text-4xl font-bold tracking-tight">{courseServiceAvailable ? value : "—"}</p>
          </div>)}
        </div>

        {!courseServiceAvailable && <div id="my-courses" role="status" className="mt-6 scroll-mt-24 rounded-2xl border border-[#f2d28d] bg-[#fff8e7] p-5 text-sm text-[#765314]">
          Course progress is temporarily unavailable. Your verified account remains secure; try again shortly.
          <form action="/dashboard" method="get" className="mt-3"><button type="submit" className="font-semibold underline">Try loading courses again</button></form>
        </div>}

        {courseServiceAvailable && (enrolledCourses.length > 0 ? <section id="my-courses" className="mt-6 scroll-mt-24 rounded-3xl border border-[#dce4ef] bg-white p-7 sm:p-9">
          <p className="eyebrow">My courses</p>
          <h2 className="mt-3 text-3xl font-semibold tracking-[-.035em]">Continue where you stopped.</h2>
          <div className="mt-6 grid gap-4">
            {enrolledCourses.map(({ course, resume, first_lesson }) => {
              const lesson = resume.last_lesson ?? first_lesson;
              const position = resume.last_lesson ? resume.last_position_seconds : 0;
              const href = lesson
                ? `/learn/${course.slug}/${lesson.slug}?t=${position}`
                : `/courses/${course.slug}`;
              return <Link key={course.slug} href={href} className="group min-w-0 rounded-2xl border border-[#dce4ef] p-4 sm:p-5 transition hover:border-[#aac3ec] hover:bg-[#f8fbff]">
                <div className="flex items-center justify-between gap-4">
                  <div className="min-w-0 break-words">
                    <h3 className="font-semibold">{course.title}</h3>
                    <p className="mt-1 text-sm text-[#60708a]">
                      {resume.last_lesson ? `Resume: ${resume.last_lesson.title} · ${resume.progress_percent}% complete` : first_lesson ? `Start: ${first_lesson.title}` : "View course details · lessons are being prepared"}
                    </p>
                  </div>
                  <ArrowRight className="size-5 shrink-0 text-[#1f5bbd] transition group-hover:translate-x-1" />
                </div>
              </Link>;
            })}
          </div>
        </section> : <div id="my-courses" className="mt-6 scroll-mt-24 rounded-3xl border border-[#dce4ef] bg-white p-7 sm:p-9">
          <div className="grid gap-8 md:grid-cols-[1fr_auto] md:items-center">
            <div>
              <span className="inline-flex rounded-full bg-[#edf3ff] px-3 py-1 text-xs font-bold text-[#1f5bbd]">Ready when you are</span>
              <h2 className="mt-5 text-3xl font-semibold tracking-[-.035em]">Your course shelf is waiting.</h2>
              <p className="mt-3 max-w-xl text-sm leading-7 text-[#60708a]">After PayFast verifies a purchase, the course appears here with a Continue Learning button and your last saved lesson position.</p>
            </div>
            <Link href="/courses" className="inline-flex items-center justify-center gap-2 rounded-full bg-[#0b2a5b] px-6 py-3.5 font-bold text-white">Choose a course <ArrowRight className="size-4" /></Link>
          </div>
        </div>)}

        <section className="mt-8">
          <div className="flex flex-wrap items-end justify-between gap-4">
            <div><p className="eyebrow">Recommended next</p><h2 className="mt-2 text-2xl font-semibold">Popular starting points</h2></div>
            <Link href="/courses" className="text-sm font-bold text-[#1f5bbd]">View all</Link>
          </div>
          <div className="mt-5 grid gap-4 md:grid-cols-2">
            {recommended.map((course) => <Link key={course.slug} href={`/courses/${course.slug}`} className="group min-w-0 break-words rounded-2xl border border-[#dce4ef] bg-white p-6 transition hover:-translate-y-1 hover:shadow-lg">
              <div className="flex items-center justify-between">
                <span className="rounded-full bg-[#edf3ff] px-3 py-1 text-xs font-bold text-[#1f5bbd]">{course.curriculum}</span>
                <ArrowRight className="size-4 text-[#60708a] transition group-hover:translate-x-1" />
              </div>
              <h3 className="mt-5 text-xl font-semibold">{course.title}</h3>
              <p className="mt-2 text-sm text-[#60708a]">{course.lessons} lessons · {course.hours} hours</p>
            </Link>)}
          </div>
        </section>
      </div>
    </section>
    <Footer />
  </main>;
}
