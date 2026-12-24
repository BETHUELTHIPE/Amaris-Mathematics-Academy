import Link from "next/link";
import { CalendarDays, Video } from "lucide-react";
import { getStudentUpcomingClasses, type StudentUpcomingClass } from "@/lib/student-api";

const classTime = new Intl.DateTimeFormat("en-ZA", {
  dateStyle: "full", timeStyle: "short", timeZone: "Africa/Johannesburg",
});

function nextStep(item: StudentUpcomingClass): string {
  if (item.status === "requested") return "Waiting for your tutor to accept.";
  if (item.status === "pending_payment") return "Pay for this class to get your Zoom link.";
  return "Your Zoom link is not ready. Contact the academy if it does not appear here before your class.";
}

/** The student's own classes that have not ended. Django gives the Zoom link only for a paid class. */
export async function StudentLiveClasses() {
  const classes = await getStudentUpcomingClasses().catch(() => null);
  return (
    <section id="live-classes" aria-labelledby="live-classes-title" className="mb-4 min-w-0 scroll-mt-36 rounded-2xl border border-[#dce4ef] bg-white p-4 sm:p-5">
      <h2 id="live-classes-title" className="text-xl font-semibold text-[#0b2347]">Your live classes</h2>
      {classes === null ? (
        <p role="status" className="mt-2 text-sm leading-6 text-[#465e7d]">We could not load your classes. Refresh to try again. Your Zoom link is also in your confirmation email.</p>
      ) : classes.length === 0 ? (
        <p className="mt-2 text-sm leading-6 text-[#465e7d]">You have no upcoming classes. When you book and pay for one, its Zoom link appears here.</p>
      ) : (
        <ul className="mt-4 grid gap-3">
          {classes.map((item) => (
            <li key={item.reference} className="grid min-w-0 gap-3 rounded-xl border border-[#dce4ef] p-4 [overflow-wrap:anywhere] md:grid-cols-[minmax(0,1fr)_auto] md:items-center">
              <div className="min-w-0">
                <h3 className="font-semibold text-[#0b2347]">{item.topic}</h3>
                <p className="mt-1 text-sm text-[#465e7d]">{item.level} with {item.tutor}</p>
                <p className="mt-1 flex items-start gap-2 text-sm font-semibold text-[#263852]"><CalendarDays aria-hidden="true" className="mt-0.5 size-4 shrink-0" />{classTime.format(new Date(item.starts_at))}</p>
                {item.zoom_join_url
                  ? <p className="mt-2 text-sm leading-6 text-[#465e7d]">Zoom link: <a href={item.zoom_join_url} target="_blank" rel="noreferrer" className="text-[#1f5bbd] underline">{item.zoom_join_url}</a><br />No Zoom app? Open the link and choose to join from your browser. If Zoom asks you to wait, your tutor has not started yet.</p>
                  : <p className="mt-2 text-sm leading-6 text-[#465e7d]">{nextStep(item)}</p>}
              </div>
              <div className="flex min-w-0 flex-col gap-2">
                {item.zoom_join_url && (
                  <a href={item.zoom_join_url} target="_blank" rel="noreferrer" aria-label={`Join Zoom class: ${item.topic}`} className="inline-flex min-h-12 items-center justify-center gap-2 rounded-xl bg-[#0d2f61] px-5 text-sm font-bold text-white hover:bg-[#1b477f]">
                    <Video aria-hidden="true" className="size-4 shrink-0" />Join Zoom class
                  </a>
                )}
                <Link href={`/book-online-live-class/confirmation?reference=${encodeURIComponent(item.reference)}`} prefetch={false} aria-label={`Booking details: ${item.topic}`} className="inline-flex min-h-11 items-center justify-center rounded-xl border border-[#cbd7e7] px-5 text-sm font-bold text-[#0d2f61] hover:bg-[#edf4ff]">
                  {item.status === "pending_payment" ? "Pay now" : "Booking details"}
                </Link>
              </div>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}
