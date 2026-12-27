import { TutorSlotFields as SlotFields } from "@/components/tutor/slot-fields";
import type { Metadata } from "next";
import { Suspense } from "react";
import Link from "next/link";
import { redirect } from "next/navigation";
import { BookOpen, CalendarDays, CheckCircle2, Clock3, FileText, LibraryBig, Plus, ShieldCheck, Video } from "lucide-react";
import { getStudentIdentity } from "@/lib/auth";
import { TutorBookingRequests } from "@/components/tutor/booking-requests";
import { ZoomLinkField } from "@/components/tutor/zoom-link-field";
import { changeZoomLinkAction, createTutorSlotAction, pauseTutorSlotAction, updateTutorSlotAction, saveTutorAcademicAction } from "@/app/tutor/actions";
import { getTutorDashboard, getTutorEarnings, getTutorMonthlyReports, TutorApiError, type TutorEarnings, type TutorMonthlyReport } from "@/lib/tutor-api";
import { TutorEarningsPanel } from "@/components/site/tutor-earnings";
import { TutorMonthlyReportsPanel } from "@/components/tutor/monthly-reports";
import { ClassRecordings } from "@/components/tutor/class-recordings";
import { TutorHistoryPanel } from "@/components/tutor/history-panel";
import { TutorTeachingDashboard } from "@/components/tutor/teaching-dashboard";
import { CurveBackdrop } from "@/components/site/hero-curve";
import { TutorLoading, TutorWorkspace } from "@/components/tutor/workspace";
import { TutorDashboardTabs, tutorSection } from "@/components/tutor/dashboard-tabs";
import { paginatePrivateRows, PrivatePagination } from "@/components/site/private-pagination";

const tools = [
  { id: undefined, href: "/tutor/dashboard/library", title: "Library", detail: "Upload textbooks and worksheets for your students to download.", icon: LibraryBig },
  { id: undefined, href: "/tutor/dashboard/personnel", title: "Employment and personnel forms", detail: "Read your agreement, ask for leave and download your private records.", icon: FileText },
  { id: "lesson-videos", href: "/tutor/dashboard/videos", title: "Lesson videos", detail: "Upload recordings and check their review status.", icon: Video },
];

export const dynamic = "force-dynamic";
export const metadata: Metadata = { title: "Tutor Dashboard — Amaris Mathematics Academy", robots: { index: false, follow: false } };

const sessionFormatter = new Intl.DateTimeFormat("en-ZA", {
  dateStyle: "medium", timeStyle: "short", timeZone: "Africa/Johannesburg",
});
const hours = (count: number) => `${count} ${count === 1 ? "hour" : "hours"}`;
function formatSessionTime(value: string): string {
  return sessionFormatter.format(new Date(value));
}

function TutorEarningsSkeleton() {
  return <section id="earnings" aria-label="Loading your private earnings" role="status" className="min-h-72 rounded-3xl border border-[#dce4ef] bg-white p-5 sm:p-8">
    <div aria-hidden="true" className="space-y-5">
      <div className="h-6 w-52 max-w-full rounded bg-[#e9eef6]" />
      <div className="h-10 w-72 max-w-full rounded bg-[#e9eef6]" />
      <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
        {Array.from({ length: 4 }, (_, index) => <div key={index} className="h-28 rounded-2xl bg-[#f1f5fb]" />)}
      </div>
    </div>
    <span className="sr-only">Loading verified private tutor earnings</span>
  </section>;
}

async function TutorEarningsDetails({ pending }: { pending: Promise<TutorEarnings | null> }) {
  return <TutorEarningsPanel earnings={await pending} />;
}

async function TutorMonthlyReportsDetails({ pending }: { pending: Promise<TutorMonthlyReport[] | null> }) {
  return <TutorMonthlyReportsPanel reports={await pending} />;
}

type DashboardSearch = { section?: string; error?: string; success?: string; slots_page?: string; bookings_page?: string; payments_page?: string };

export default async function TutorDashboardPage({ searchParams }: { searchParams: Promise<DashboardSearch> }) {
  // Authorize the verified identity before starting even a private tutor API fetch.
  // An anonymous or unverified visitor must not render the dashboard route,
  // including the insufficient-permissions page shown to verified students.
  const identity = await getStudentIdentity();
  if (!identity) redirect("/tutor/login");
  if (!identity.emailVerified) {
    redirect(`/tutor/verify-email?email=${encodeURIComponent(identity.email)}`);
  }

  const notices = await searchParams;
  return <TutorWorkspace><Suspense fallback={<TutorLoading label="Loading your tutor dashboard…" />}>
    <TutorDashboardContent notices={notices} />
  </Suspense></TutorWorkspace>;
}

async function TutorDashboardContent({ notices }: { notices: DashboardSearch }) {
  const active = tutorSection(notices.section, notices.payments_page);
  // Fetch only the selected workflow. Django authorizes each private read independently.
  const pendingEarnings = active === "earnings"
    ? getTutorEarnings(notices.payments_page).catch((): TutorEarnings | null => null)
    : null;
  const pendingReports = active === "earnings"
    ? getTutorMonthlyReports().catch((): TutorMonthlyReport[] | null => null)
    : null;
  let dashboard: Awaited<ReturnType<typeof getTutorDashboard>>;
  try {
    dashboard = await getTutorDashboard();
  } catch (error) {
    if (error instanceof TutorApiError && error.status === 401 && error.message.includes("Sign in")) {
      redirect("/tutor/login");
    }
    const denied = error instanceof TutorApiError && [401, 403].includes(error.status);
    return (
        <section className="mx-auto max-w-2xl px-5 py-20">
          <div className="rounded-[2rem] border border-[#dce4ef] bg-white p-9">
            <ShieldCheck className="size-10 text-[#1f5bbd]" />
            <h1 className="mt-5 text-3xl font-semibold">{denied ? "Tutor access requires approval" : "Tutor service unavailable"}</h1>
            <p className="mt-4 leading-7 text-[#60708a]">
              {denied
                ? "Your email must be verified and the academy must approve you as a tutor. A student account alone does not open this page."
                : "We could not reach your private tutor dashboard. Please try again shortly."}
            </p>
            <div className="mt-7 flex flex-wrap gap-3">
              <Link href="/tutor/login" prefetch={false} className="rounded-full bg-[#0b2a5b] px-6 py-3 font-bold text-white">Tutor sign in</Link>
              <Link href="/contact" className="rounded-full border border-[#dce4ef] px-6 py-3 font-bold text-[#1f5bbd]">Contact academy</Link>
            </div>
          </div>
        </section>
    );
  }

  const slotHistory = paginatePrivateRows(dashboard.slots, notices.slots_page, 8);
  const bookingHistory = paginatePrivateRows(dashboard.bookings.filter((booking) => !booking.answer_due), notices.bookings_page, 8);

  return (
    <>
      <section className="relative overflow-hidden bg-[#07152d] text-white">
        <div aria-hidden="true" className="absolute inset-0 [mask-image:linear-gradient(to_right,transparent_45%,#000_80%)]"><CurveBackdrop only="wide" /></div>
        <div className="relative mx-auto max-w-7xl px-5 py-10 lg:px-8 lg:py-14">
          <p className="text-sm font-bold text-[#ffcc66]">Private tutor workspace</p>
          <div className="mt-3 flex flex-wrap items-start justify-between gap-5">
            <div className="min-w-0 [overflow-wrap:anywhere]">
              <h1 className="text-4xl font-semibold tracking-tight">Welcome, {dashboard.tutor.name}.</h1>
              {dashboard.tutor.number && <p className="mt-3 text-sm font-bold text-[#ffcc66]">Tutor number: {dashboard.tutor.number}</p>}
              <p className="mt-3 max-w-2xl text-sm leading-7 text-white/70">Manage your Zoom class timetable, booking details and teaching hours from one secure dashboard.</p>
            </div>
          </div>
          <div className="mt-8 grid grid-cols-3 gap-2 sm:gap-4">
            {[
              ["Published upcoming slots", String(dashboard.summary.upcoming_slots), CalendarDays],
              ["Confirmed classes", String(dashboard.summary.confirmed_classes), BookOpen],
              ["Rate per hour", `R${dashboard.rate_per_hour}`, Clock3],
            ].map(([label, value, Icon]) => {
              const Graphic = Icon as typeof CalendarDays;
              return <div key={String(label)} className="min-w-0 rounded-2xl border border-white/15 bg-[#1c2a42] p-3 sm:p-5"><Graphic aria-hidden="true" className="size-5 text-[#ffcc66]" /><p className="mt-3 text-base font-bold sm:mt-4 sm:text-2xl">{String(value)}</p><p className="mt-1 text-xs text-white/75 sm:text-sm">{String(label)}</p></div>;
            })}
          </div>
        </div>
      </section>

      <div className="mx-auto max-w-7xl space-y-8 px-5 py-10 lg:px-8 lg:py-14">
        {notices.success && <div role="status" className="flex items-center gap-3 rounded-xl border border-[#a7ddcb] bg-[#ebfbf4] p-4 text-sm text-[#136950] [overflow-wrap:anywhere]"><CheckCircle2 className="size-5 shrink-0" />{notices.success.slice(0, 180)}</div>}
        {notices.error && <div role="alert" className="rounded-xl border border-[#f5c2bf] bg-[#fff3f3] p-4 text-sm text-[#9b2525] [overflow-wrap:anywhere]">{notices.error.slice(0, 180)}</div>}
        <TutorBookingRequests bookings={dashboard.bookings.filter((booking) => booking.answer_due)} recorded={dashboard.recording_enabled === true} />
        <nav aria-label="Tutor tools" className="grid gap-3 md:grid-cols-3 md:gap-4">
          {tools.map(({ id, href, title, detail, icon: Icon }) => <Link key={href} id={id} href={href} prefetch={false} className="flex min-w-0 items-start gap-4 rounded-2xl border border-[#dce4ef] bg-white p-5 text-[#0b2a5b] hover:border-[#b7d0f0] hover:bg-[#edf3ff]">
            <span className="grid size-11 shrink-0 place-items-center rounded-xl bg-[#edf3ff] text-[#1f5bbd]"><Icon aria-hidden="true" className="size-5" /></span>
            <div className="min-w-0"><h2 className="text-lg font-semibold">{title}</h2><p className="mt-1 text-sm leading-6 text-[#60708a]">{detail}</p></div>
          </Link>)}
        </nav>
        <div id="dashboard-section" className="min-w-0 space-y-4 scroll-mt-8">
          <TutorDashboardTabs active={active} />
          {active === "teaching" && <TutorTeachingDashboard activity={dashboard.teaching_activity} />}
          {active === "performance" && <TutorTeachingDashboard activity={dashboard.teaching_activity} academic={dashboard.academic_activity} mode="performance" />}
          {pendingEarnings && <div className="space-y-6"><Suspense fallback={<TutorEarningsSkeleton />}><TutorEarningsDetails pending={pendingEarnings} /></Suspense>{pendingReports && <Suspense fallback={<p role="status" className="rounded-3xl border border-[#dce4ef] bg-white p-5 text-sm sm:p-8">Loading your monthly reports…</p>}><TutorMonthlyReportsDetails pending={pendingReports} /></Suspense>}<TutorHistoryPanel history={dashboard.analytics} /></div>}
        </div>
        {active === "teaching" && <>
        <section className="rounded-[2rem] border border-[#dce4ef] bg-white p-6 sm:p-9" aria-labelledby="new-tutor-slot">
          <div className="flex items-start gap-4">
            <span className="grid size-12 shrink-0 place-items-center rounded-xl bg-[#edf3ff] text-[#1f5bbd]"><Plus className="size-6" /></span>
            <div>
              <p className="eyebrow">Manage availability</p>
              <h2 id="new-tutor-slot" className="mt-2 text-2xl font-semibold">Offer a new live Zoom class</h2>
              <p className="mt-2 text-sm leading-7 text-[#60708a]">Choose your teaching hours and Zoom link. All times are South Africa Standard Time (SAST).</p>
            </div>
          </div>
          <form action={createTutorSlotAction} className="mt-7 grid gap-5">
            <SlotFields />
            <button type="submit" className="min-h-12 rounded-full bg-[#0b2a5b] px-6 font-bold text-white hover:bg-[#123d79]">Publish tutor availability</button>
          </form>
        </section>

        <section id="slots-list" className="scroll-mt-28" aria-labelledby="my-slots">
          <div className="flex flex-wrap items-end justify-between gap-3">
            <div><p className="eyebrow">My timetable</p><h2 id="my-slots" className="mt-2 text-3xl font-semibold tracking-tight">Your teaching slots</h2></div>
            <Link href="/book-online-live-class" className="text-sm font-bold text-[#1f5bbd]">See public booking page →</Link>
          </div>
          {dashboard.slots.length === 0 ? (
            <div className="mt-5 rounded-2xl border border-[#dce4ef] bg-white p-7 text-sm text-[#60708a]">No classes have been published yet. Use the form above to offer your first session.</div>
          ) : (
            <div className="mt-5 grid gap-4 lg:grid-cols-2">
              {slotHistory.rows.map((slot) => {
                const editable = slot.editable;
                return (
                  <article key={slot.id} className="min-w-0 rounded-2xl border border-[#dce4ef] bg-white p-6">
                    <div className="flex items-center justify-between gap-3">
                      <span className="min-w-0 text-sm font-semibold text-[#1f5bbd] [overflow-wrap:anywhere]">{slot.programme.toUpperCase()} · {slot.level}</span>
                      <span className="shrink-0 rounded-full bg-[#f1f5fb] px-3 py-1 text-xs font-bold text-[#263852]">{slot.reserved ? "Reserved" : slot.is_active ? "Published" : "Paused"}</span>
                    </div>
                    <h3 className="mt-3 text-xl font-semibold">{slot.subject === "mathematics" ? "Mathematics" : "Mathematical Literacy"}</h3>
                    <p className="mt-3 flex items-center gap-2 text-sm text-[#60708a]"><CalendarDays className="size-4" />{sessionFormatter.formatRange(new Date(slot.starts_at), new Date(slot.ends_at))}</p>
                    <p className="mt-2 flex items-center gap-2 text-sm text-[#60708a]"><Clock3 className="size-4" />{hours(slot.duration_hours)} · R{slot.price}</p>
                    {editable ? (
                      <div className="mt-5">
                        <details className="rounded-xl border border-[#dce4ef] p-4">
                          <summary className="cursor-pointer font-semibold text-[#1f5bbd]">Edit session details</summary>
                          <form action={updateTutorSlotAction} className="mt-5 grid gap-4">
                            <input type="hidden" name="slot_id" value={slot.id} />
                            <SlotFields slot={slot} />
                            <button type="submit" className="min-h-11 rounded-full bg-[#0b2a5b] px-5 font-semibold text-white">Save changes</button>
                          </form>
                        </details>
                        {slot.is_active && <form action={pauseTutorSlotAction} className="mt-3"><input type="hidden" name="slot_id" value={slot.id} /><button type="submit" className="text-sm font-semibold text-[#ae3232] underline underline-offset-4">Pause this unbooked slot</button></form>}
                      </div>
                    ) : <p className="mt-5 text-xs leading-6 text-[#60708a]">Reserved or past sessions cannot be changed online. Contact Amaris support for assistance.</p>}
                  </article>
                );
              })}
            </div>
          )}
          <PrivatePagination basePath="/tutor/dashboard" anchor="slots-list" queryKey="slots_page" current={slotHistory.current} totalPages={slotHistory.totalPages} preserve={{ bookings_page: bookingHistory.current }} />
        </section>

        <section id="bookings-list" className="scroll-mt-28" aria-labelledby="my-bookings">
          <p className="eyebrow">Private teaching schedule</p>
          <h2 id="my-bookings" className="mt-2 text-3xl font-semibold tracking-tight">Student bookings</h2>
          {bookingHistory.rows.length === 0 ? (
            <div className="mt-5 rounded-2xl border border-[#dce4ef] bg-white p-7 text-sm text-[#60708a]">Your paid and pending class bookings will appear here automatically.</div>
          ) : (
            <div className="mt-5 grid gap-4 lg:grid-cols-2">
              {bookingHistory.rows.map((booking) => (
                <article key={booking.reference} className="min-w-0 rounded-2xl border border-[#dce4ef] bg-white p-6 [overflow-wrap:anywhere]">
                  <div className="flex flex-wrap items-start justify-between gap-3">
                    <div className="min-w-0"><p className="text-sm font-bold text-[#1f5bbd]">{booking.level} · {booking.topic}</p><h3 className="mt-2 text-xl font-semibold">{booking.duration_hours}-hour Zoom lesson</h3></div>
                    <span className="rounded-full bg-[#edf3ff] px-3 py-1 text-xs font-bold capitalize text-[#1f5bbd]">{booking.status.replaceAll("_", " ")}</span>
                  </div>
                  <p className="mt-3 flex items-center gap-2 text-sm text-[#60708a]"><CalendarDays className="size-4" />{formatSessionTime(booking.starts_at)}</p>
                  <p className="mt-2 text-sm text-[#60708a]">Booking {booking.reference} · R{booking.amount}</p>
                  {booking.student_email && <p className="mt-3 text-sm text-[#263852]">{booking.school_teacher ? "School teacher in training" : "Student"}: {booking.student_name} · {booking.student_email}</p>}
                  {booking.teacher_note && <p className="mt-1 text-sm text-[#60708a]">{booking.teacher_note}</p>}
                  {booking.zoom_join_url && (
                    <a href={booking.zoom_join_url} target="_blank" rel="noopener noreferrer" className="mt-5 inline-flex min-h-11 items-center gap-2 rounded-full bg-[#0b2a5b] px-5 text-sm font-bold text-white">
                      <Video className="size-4" /> Open Zoom class
                    </a>
                  )}
                  {booking.zoom_link_editable && (
                    <details className="mt-4 rounded-xl border border-[#dce4ef] p-4">
                      <summary className="cursor-pointer font-semibold text-[#1f5bbd]">Change the Zoom link</summary>
                      <form action={changeZoomLinkAction} className="mt-4 grid gap-3">
                        <input type="hidden" name="reference" value={booking.reference} />
                        <ZoomLinkField>We email the new link to a student who has paid.</ZoomLinkField>
                        <button type="submit" className="min-h-11 rounded-full bg-[#0b2a5b] px-4 text-sm font-semibold text-white">Save new link</button>
                      </form>
                    </details>
                  )}
                  {booking.decline_reason && <p className="mt-3 text-sm text-[#263852]">Your reason: {booking.decline_reason}</p>}
                  {!booking.student_email && booking.status !== "declined" && <p className="mt-3 text-xs text-[#60708a]">Student details and Zoom access are shown after verified payment.</p>}
                  {(booking.recording_upload || Boolean(booking.recordings?.length)) && (
                    <ClassRecordings reference={booking.reference} initial={booking.recordings ?? []} canUpload={booking.recording_upload === true} />
                  )}
                  {booking.academic_editable && <details className="mt-4 rounded-xl border border-[#dce4ef] p-4">
                    <summary className="cursor-pointer font-semibold text-[#1f5bbd]">Record attendance, assessment and homework</summary>
                    {booking.zoom_joined_at && <p className="mt-3 text-sm text-[#13715f]">Zoom confirmed a student join at {formatSessionTime(booking.zoom_joined_at)}. This does not verify full-session attendance.</p>}
                    {booking.homework_uploaded && <a href={`/api/homework/${encodeURIComponent(booking.reference)}?role=tutor`} className="mt-3 inline-block font-semibold text-[#1f5bbd] underline">Download submitted homework</a>}
                    <form action={saveTutorAcademicAction} className="mt-4 grid gap-3 text-sm">
                      <input type="hidden" name="reference" value={booking.reference} />
                      <label className="grid gap-1">Attendance (tutor recorded)<select name="attendance" defaultValue={booking.academic_record?.attendance ?? ""} className="min-h-11 rounded border p-2"><option value="">Not recorded</option><option value="attended">Attended</option><option value="missed">Missed</option><option value="excused">Excused</option></select></label>
                      <label className="grid gap-1">Assessment score (%)<input name="score" type="number" min={0} max={100} step={1} defaultValue={booking.academic_record?.score ?? ""} className="min-h-11 rounded border p-2" /></label>
                      <label className="grid gap-1">Homework submission (tutor recorded)<select name="homework" defaultValue={booking.academic_record?.homework ?? ""} className="min-h-11 rounded border p-2"><option value="">Not assigned / not recorded</option><option value="assigned">Assigned, not submitted</option><option value="submitted">Submitted</option></select></label>
                      <button type="submit" className="min-h-11 rounded-full bg-[#0b2a5b] px-4 font-semibold text-white">Save academic results</button>
                    </form>
                  </details>}
                </article>
              ))}
            </div>
          )}
          <PrivatePagination basePath="/tutor/dashboard" anchor="bookings-list" queryKey="bookings_page" current={bookingHistory.current} totalPages={bookingHistory.totalPages} preserve={{ slots_page: slotHistory.current }} />
        </section>
        </>}
      </div>
    </>
  );
}
