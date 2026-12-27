import type { Metadata } from "next";
import { Suspense } from "react";
import Link from "next/link";
import {
  ArrowRight,
  BookOpen,
  Calculator,
  CalendarDays,
  CheckCircle2,
  FileText,
  ShieldCheck,
  Video,
} from "lucide-react";
import { requireVerifiedStudent } from "@/lib/auth";
import styles from "@/components/site/student-dashboard.module.css";
import { StudentContactDetails } from "@/components/site/student-contact-details";
import { StudentDashboardShell } from "@/components/site/student-dashboard-shell";
import { paginatePrivateRows, PrivatePagination } from "@/components/site/private-pagination";
import { StudentOrderAlerts } from "@/components/site/student-order-alerts";
import { StudentLiveClasses } from "@/components/site/student-live-classes";
import { StudentWorkflowVisuals } from "@/components/site/student-workflow-visuals";
import { StudentCurriculumContext } from "@/components/site/student-curriculum-context";
import { NewYearGrade } from "@/components/site/new-year-grade";
import { SchoolRequests } from "@/components/site/school-sharing";
import { getNewYear, getSchoolSharing, getStudentCurriculum, getStudentNumber, getTeaching } from "@/lib/student-api";
import { getStudentCourses, getStudentOrders, getStudentVideoRequests } from "@/lib/student-api";

export const dynamic = "force-dynamic";
export const metadata: Metadata = {
  title: "Student Dashboard",
  robots: { index: false, follow: false },
};


type StudentCourse = Awaited<ReturnType<typeof getStudentCourses>>[number];

function courseDestination({ course, resume }: StudentCourse) {
  const lesson = resume.last_lesson;
  return lesson
    ? `/learn/${encodeURIComponent(course.slug)}/${encodeURIComponent(lesson.slug)}?t=${resume.last_position_seconds}`
    : course.first_lesson_slug
      ? `/learn/${encodeURIComponent(course.slug)}/${encodeURIComponent(course.first_lesson_slug)}`
      : `/courses/${encodeURIComponent(course.slug)}`;
}

function StudentNextStep({
  courses: enrolled,
  available,
}: {
  courses: StudentCourse[];
  available: boolean;
}) {
  const next = enrolled.find(item => item.resume.last_lesson && item.resume.progress_percent < 100)
    ?? enrolled.find(item => item.resume.progress_percent < 100)
    ?? enrolled[0];
  const lesson = next?.resume.last_lesson;
  const href = !available ? "/dashboard/library" : next ? courseDestination(next) : "/courses";
  const label = !available ? "Open my library" : !next ? "Browse courses" : lesson
    ? next.resume.progress_percent >= 100 ? "Review lesson" : "Resume lesson"
    : next.course.first_lesson_slug ? "Start first lesson" : "Open course";
  const title = !available ? "Course progress is temporarily unavailable." : next?.course.title ?? "Find your first course.";
  const description = !available
    ? "Your account remains secure. You can open your library while we reconnect to course progress."
    : lesson ? `Continue with ${lesson.title}. Your lesson position is saved.`
      : next ? "Pick up this course from its first available lesson." : "Explore a topic at your level and learn at your own pace.";

  return (
    <section aria-labelledby="student-next-step" className={`${styles.nextStep} grid min-w-0 gap-4 rounded-2xl border border-[#d3e2f5] px-4 py-5 sm:px-6 md:grid-cols-[minmax(0,1fr)_auto] md:items-center`}>
      <div className="min-w-0">
        <p className="flex items-center gap-2 text-sm font-bold text-[#17488b]">
          <BookOpen aria-hidden="true" className="size-4 shrink-0" /> Your next step
        </p>
        <h2 id="student-next-step" className="mt-2 text-xl font-semibold tracking-tight text-[#0b2347] [overflow-wrap:anywhere] sm:text-2xl">{title}</h2>
        <p className="mt-1 max-w-xl text-sm leading-6 text-[#465e7d] [overflow-wrap:anywhere]">{description}</p>
      </div>
      <Link href={href} prefetch={false} data-dashboard-primary-action className={`${styles.action} inline-flex min-h-11 min-w-0 items-center justify-center gap-2 rounded-xl bg-[#0d2f61] px-4 py-2.5 text-center text-sm font-bold text-white hover:bg-[#1b477f] md:w-auto`}>
        {label}<ArrowRight aria-hidden="true" className={`${styles.arrow} size-4 shrink-0`} />
      </Link>
    </section>
  );
}

function StudentDashboardSkeleton() {
  return <div role="status" aria-label="Loading your private dashboard" className="space-y-4">
    <div aria-hidden="true" className="min-h-32 rounded-2xl border border-[#d3e2f5] bg-white p-5">
      <div className="h-4 w-24 rounded bg-[#e9eef6]" />
      <div className="mt-3 h-6 w-48 max-w-full rounded bg-[#e9eef6]" />
    </div>
    <div className="grid grid-cols-2 gap-3 xl:grid-cols-4" aria-hidden="true">
      {Array.from({ length: 4 }, (_, index) => <div key={index} className="h-32 rounded-2xl border border-[#dce4ef] bg-white p-5">
        <div className="h-4 w-24 rounded bg-[#e9eef6]" />
        <div className="mt-5 h-9 w-16 rounded bg-[#e9eef6]" />
      </div>)}
    </div>
    <div aria-hidden="true" className="min-h-64 rounded-3xl border border-[#dce4ef] bg-white p-6">
      <div className="h-6 w-52 max-w-full rounded bg-[#e9eef6]" />
      <div className="mt-5 h-24 rounded-2xl bg-[#f1f5fa]" />
    </div>
    <span className="sr-only">Loading your courses, orders and learning progress</span>
  </div>;
}

function loadSecondaryDashboard() {
  return Promise.allSettled([getStudentVideoRequests(), getStudentOrders()]);
}

async function StudentDashboardContent({ coursesPage, videosPage }: { coursesPage?: string; videosPage?: string }) {
  // Keep all three private reads parallel. The primary course action can now
  // appear without waiting for orders or video-request history.
  const pendingSecondary = loadSecondaryDashboard();
  let enrolledCourses: StudentCourse[] = [];
  let courseServiceAvailable = true;
  try {
    enrolledCourses = await getStudentCourses();
  } catch {
    courseServiceAvailable = false;
  }

  return <>
    <StudentNextStep courses={enrolledCourses} available={courseServiceAvailable} />
    <Suspense fallback={<div role="status" aria-label="Loading the rest of your dashboard" className="mt-4 min-h-40 rounded-2xl border border-[#dce4ef] bg-white p-4">
      <div aria-hidden="true" className="h-4 w-32 rounded bg-[#e9eef6]" />
      <span className="sr-only">Loading learning activity and video requests</span>
    </div>}>
      <StudentDashboardDetails
        enrolledCourses={enrolledCourses}
        courseServiceAvailable={courseServiceAvailable}
        pendingSecondary={pendingSecondary}
        coursesPage={coursesPage}
        videosPage={videosPage}
      />
    </Suspense>
  </>;
}

async function StudentDashboardDetails({
  enrolledCourses,
  courseServiceAvailable,
  pendingSecondary,
  coursesPage,
  videosPage,
}: {
  enrolledCourses: StudentCourse[];
  courseServiceAvailable: boolean;
  pendingSecondary: ReturnType<typeof loadSecondaryDashboard>;
  coursesPage?: string;
  videosPage?: string;
}) {
  const [videoResult, ordersResult] = await pendingSecondary;
  const videoRequestServiceAvailable = videoResult.status === "fulfilled";
  const videoRequests = videoResult.status === "fulfilled" ? videoResult.value : [];
  const orderServiceAvailable = ordersResult.status === "fulfilled";
  const orders = ordersResult.status === "fulfilled" ? ordersResult.value : [];

  const coursesStarted = enrolledCourses.filter((item) => item.resume.last_lesson).length;
  const courseHistory = paginatePrivateRows(enrolledCourses, coursesPage, 8);
  const videoHistory = paginatePrivateRows(videoRequests, videosPage, 8);


  return <>
        <StudentOrderAlerts orders={orders} />
        <section aria-label="Learning at a glance" className="mt-4 grid min-w-0 grid-cols-2 gap-3 xl:grid-cols-4">
          {[
            ["My courses", courseServiceAvailable ? String(enrolledCourses.length) : "—"],
            ["Courses started", courseServiceAvailable ? String(coursesStarted) : "—"],
            ["Video requests", videoRequestServiceAvailable ? String(videoRequests.length) : "—"],
            ["Certificates earned", "0"],
          ].map(([label, value]) => <div key={label} className="min-w-0 rounded-xl border border-[#dce4ef] bg-white px-3 py-4 sm:px-5">
            <p className="text-xs font-semibold leading-5 text-[#465e7d] [overflow-wrap:anywhere] sm:text-sm">{label}</p>
            <p className="mt-1 text-3xl font-bold tabular-nums tracking-tight text-[#0b2347]">{value}</p>
          </div>)}
        </section>

        {!videoRequestServiceAvailable && <div className="mt-6 rounded-2xl border border-[#f2d28d] bg-[#fff8e7] p-5 text-sm text-[#765314]">
          Video-request progress is temporarily unavailable. Your documents and paid tickets remain private; try again shortly.
        </div>}

        <StudentWorkflowVisuals
          orders={orders}
          courses={enrolledCourses}
          ordersAvailable={orderServiceAvailable}
          coursesAvailable={courseServiceAvailable}
        />

        {enrolledCourses.length > 0 ? <section id="my-courses" className="mt-6 min-w-0 scroll-mt-36 rounded-3xl border border-[#dce4ef] bg-white p-5 sm:p-9">
          <p className="eyebrow">My courses</p>
          <h2 className="mt-3 text-3xl font-semibold tracking-[-.035em]">Continue where you stopped.</h2>
          <div className="mt-6 grid gap-4">
            {courseHistory.rows.map((item) => {
              const { course, resume } = item;
              const lesson = resume.last_lesson;
              const href = courseDestination(item);
              return <Link key={course.slug} href={href} prefetch={false} className={`${styles.rowLink} block min-w-0 rounded-xl border border-[#dce4ef] p-4 hover:border-[#aac3ec] hover:bg-[#f8fbff]`}>
                <div className="flex items-center justify-between gap-4">
                  <div className="min-w-0">
                    <h3 className="font-semibold [overflow-wrap:anywhere]">{course.title}</h3>
                    <p className="mt-1 text-sm text-[#60708a] [overflow-wrap:anywhere]">
                      {lesson ? `Resume: ${lesson.title} · ${resume.progress_percent}% complete` : "Start your first lesson"}
                    </p>
                  </div>
                  <ArrowRight aria-hidden="true" className={`${styles.arrow} size-5 shrink-0 text-[#1f5bbd]`} />
                </div>
              </Link>;
            })}
          </div>
          <PrivatePagination basePath="/dashboard" anchor="my-courses" queryKey="courses_page" current={courseHistory.current} totalPages={courseHistory.totalPages} preserve={{ videos_page: videoHistory.current }} />
        </section> : !courseServiceAvailable ? <section id="my-courses" className="mt-6 min-w-0 scroll-mt-36 rounded-2xl border border-[#dce4ef] bg-white p-5"><h2 className="text-xl font-semibold">My courses</h2><p className="mt-2 text-sm text-[#465e7d]">We could not load your course shelf. Refresh to try again.</p></section> : <div id="my-courses" className="mt-6 min-w-0 scroll-mt-36 rounded-3xl border border-[#dce4ef] bg-white p-5 sm:p-9">
          <div className="grid gap-8 md:grid-cols-[1fr_auto] md:items-center">
            <div>
              <span className="inline-flex rounded-full bg-[#edf3ff] px-3 py-1 text-xs font-bold text-[#1f5bbd]">Ready when you are</span>
              <h2 className="mt-5 text-3xl font-semibold tracking-[-.035em]">Your course shelf is waiting.</h2>
              <p className="mt-3 max-w-xl text-sm leading-7 text-[#60708a]">After PayFast verifies a purchase, the course appears here with a Continue Learning button and your last saved lesson position.</p>
            </div>
            <Link href="/courses" className="inline-flex min-h-12 w-full items-center justify-center gap-2 rounded-full bg-[#0b2a5b] px-5 py-3.5 text-center font-bold text-white sm:w-fit">Choose a course <ArrowRight className="size-4" /></Link>
          </div>
        </div>}

        <section id="requested-videos" className="mt-7 min-w-0 scroll-mt-36 rounded-2xl border border-[#dce4ef] bg-white p-4 sm:p-7">
          <div className="flex flex-col justify-between gap-4 sm:flex-row sm:items-end">
            <div><p className="eyebrow">My requested videos</p><h2 className="mt-2 text-2xl font-semibold">Paid queue and completed lessons</h2></div>
            <Link href="/request-a-video" prefetch={false} className={`${styles.action} inline-flex min-h-11 min-w-0 items-center justify-center gap-2 rounded-xl border border-[#bad0eb] bg-[#edf4ff] px-3 text-center text-sm font-bold text-[#0b2a5b] hover:bg-[#e1edfc]`}><Video aria-hidden="true" className="size-4 shrink-0" /> Request a topic video</Link>
          </div>
          {videoRequests.length ? <div className="mt-6 grid gap-3">
            {videoHistory.rows.map((item) => <Link key={item.request_reference} href={`/request-a-video/confirmation?reference=${encodeURIComponent(item.request_reference)}`} prefetch={false} className={`${styles.rowLink} min-w-0 rounded-xl border border-[#dce4ef] p-4 hover:border-[#aac3ec] hover:bg-[#f8fbff]`}>
              <div className="flex items-center justify-between gap-4">
                <div className="min-w-0"><h3 className="font-semibold [overflow-wrap:anywhere]">{item.topic}</h3><p className="mt-1 text-sm text-[#60708a] [overflow-wrap:anywhere]">{item.status_label}{item.queue_position ? ` · Queue ${item.queue_position}` : ""}{item.ticket_number ? ` · ${item.ticket_number}` : ""}</p></div>
                <ArrowRight aria-hidden="true" className={`${styles.arrow} size-5 shrink-0 text-[#1f5bbd]`} />
              </div>
            </Link>)}
          </div> : videoRequestServiceAvailable ? <p className="mt-5 text-sm leading-7 text-[#60708a]">No video requests yet. Upload a question, assignment or past paper and choose the explanation you need.</p> : null}
          <PrivatePagination basePath="/dashboard" anchor="requested-videos" queryKey="videos_page" current={videoHistory.current} totalPages={videoHistory.totalPages} preserve={{ courses_page: courseHistory.current }} />
        </section>


  </>;
}

export default async function DashboardPage({ searchParams }: {
  searchParams: Promise<{ courses_page?: string; videos_page?: string }>;
}) {
  // Authorize before streaming any personal information. Suspense never
  // bypasses the verified student boundary or private no-store API requests.
  const user = await requireVerifiedStudent("/dashboard");
  const firstName = user.firstName;
  const profileSaved = user.emailVerified;
  const [{ courses_page, videos_page }, scope, studentNumber, newYear, schools, teaching] = await Promise.all([
    searchParams, getStudentCurriculum().catch(() => undefined), getStudentNumber().catch(() => null),
    getNewYear().catch(() => null), getSchoolSharing().catch(() => []),
    getTeaching(),
  ]);
  const teacher = teaching !== null;
  return <StudentDashboardShell
    active="overview"
    title={`Welcome, ${firstName}.`}
    description={teacher ? "Request a training video, book a live session and work with the AI Tutor, for every grade you teach."
      : "Pick up a lesson, explore a course, and keep your work in one place."}
    headerDetails={
      <section aria-label="Your contact details" className="mt-4 min-w-0 rounded-xl bg-white px-4 pb-4 pt-1">
        <StudentContactDetails student={user} number={studentNumber} teacher={teacher} columns />
      </section>
    }
    headerAside={
      <div className="flex min-w-0 flex-col gap-2 md:shrink-0 md:items-end">
        <Link
          href="/book-online-live-class"
          prefetch={false}
          className={`${styles.action} inline-flex min-h-12 w-full items-center justify-center gap-2 rounded-xl bg-[#ffda8b] px-4 py-2.5 text-center text-sm font-bold text-[#0b2347] hover:bg-[#ffe8b6] focus-visible:outline-2 focus-visible:outline-offset-4 focus-visible:outline-white sm:w-fit`}
        >
          <CalendarDays aria-hidden="true" className="size-5 shrink-0" />
          {teacher ? "Book a live session" : "Book an online class"}
        </Link>
        <Link
          href="/request-a-video"
          prefetch={false}
          className={`${styles.action} inline-flex min-h-12 w-full items-center justify-center gap-2 rounded-xl border border-[#d9e7fc] bg-white px-4 py-2.5 text-center text-sm font-bold text-[#0b2347] hover:bg-[#edf4ff] focus-visible:outline-2 focus-visible:outline-offset-4 focus-visible:outline-white sm:w-fit`}
        >
          <Video aria-hidden="true" className="size-5 shrink-0" />
          {teacher ? "Request a training video" : "Request a topic video"}
        </Link>
        {teacher && <Link
          href="/dashboard/ai-math-tutor"
          prefetch={false}
          className={`${styles.action} inline-flex min-h-12 w-full items-center justify-center gap-2 rounded-xl border border-[#d9e7fc] bg-white px-4 py-2.5 text-center text-sm font-bold text-[#0b2347] hover:bg-[#edf4ff] focus-visible:outline-2 focus-visible:outline-offset-4 focus-visible:outline-white sm:w-fit`}
        >
          <Calculator aria-hidden="true" className="size-5 shrink-0" />
          Open the AI Tutor
        </Link>}
        <div className={`inline-flex max-w-full self-start items-center gap-2 rounded-xl px-3 py-2 text-left text-sm font-semibold leading-5 md:self-end ${profileSaved ? "bg-[#daf5ec] text-[#13715f]" : "bg-[#fff3d6] text-[#7b5710]"}`}>
          {profileSaved ? <CheckCircle2 className="size-4" /> : <ShieldCheck className="size-4" />}
          {profileSaved ? "Email verified · profile active" : "Email verified"}
        </div>
      </div>
    }
  >
    <NewYearGrade newYear={newYear} />
    <SchoolRequests schools={schools} />
    <StudentCurriculumContext scope={scope} teaching={teaching} page="/dashboard" />
    <Suspense fallback={<p role="status" className="mb-4 min-h-24 rounded-2xl border border-[#dce4ef] bg-white p-4 text-sm text-[#465e7d] sm:p-5">Loading your live classes…</p>}>
      <StudentLiveClasses />
    </Suspense>
    <section aria-labelledby="dashboard-exam-papers" className="mb-4 flex min-w-0 flex-wrap items-center justify-between gap-4 rounded-2xl border border-[#dce4ef] bg-white p-4 sm:p-5">
      <div className="min-w-0">
        <h2 id="dashboard-exam-papers" className="font-semibold text-[#0b2347]">Past papers &amp; memos</h2>
        <p className="mt-1 text-sm leading-6 text-[#465e7d]">Practise with official question papers, then check your answers against the marking guidelines.</p>
      </div>
      <Link href="/dashboard/exam-papers" prefetch={false} className={`${styles.action} inline-flex min-h-11 items-center gap-2 rounded-xl border border-[#cbd7e7] px-4 py-2.5 text-sm font-bold text-[#0d2f61] hover:bg-[#edf4ff]`}>
        <FileText aria-hidden="true" className="size-4 shrink-0" />Browse exam papers
      </Link>
    </section>
    <Suspense fallback={<StudentDashboardSkeleton />}>
      <StudentDashboardContent coursesPage={courses_page} videosPage={videos_page} />
    </Suspense>
  </StudentDashboardShell>;
}
