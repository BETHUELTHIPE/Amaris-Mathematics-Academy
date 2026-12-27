import { CalendarDays, Clock3 } from "lucide-react";
import { answerBookingAction } from "@/app/tutor/actions";
import { ZoomLinkField } from "@/components/tutor/zoom-link-field";
import type { TutorBooking } from "@/lib/tutor-api";

const reasons = [
  "I am not available at this time.",
  "I already have another commitment at this time.",
  "I do not teach this subject or level.",
  "I need more time to prepare for this topic.",
  "I am on leave.",
];

const whenFormatter = new Intl.DateTimeFormat("en-ZA", {
  dateStyle: "full", timeStyle: "short", timeZone: "Africa/Johannesburg",
});
const when = (value: string) => whenFormatter.format(new Date(value));

/** Students who booked this tutor and are waiting for an answer. */
export function TutorBookingRequests({ bookings, recorded }: { bookings: TutorBooking[]; recorded: boolean }) {
  if (bookings.length === 0) return <div id="requests" />;
  const inputClass = "min-h-11 w-full min-w-0 rounded-xl border border-[#c9d5e5] bg-white px-3 font-normal";
  return (
    <section id="requests" className="scroll-mt-28 rounded-[2rem] border-2 border-[#ffcc66] bg-white p-6 sm:p-9" aria-labelledby="booking-requests">
      <p className="eyebrow">Waiting for your answer</p>
      <h2 id="booking-requests" className="mt-2 text-3xl font-semibold tracking-tight">
        {bookings.length === 1 ? "You have 1 booking to answer" : `You have ${bookings.length} bookings to answer`}
      </h2>
      <div className="mt-5 grid gap-4 lg:grid-cols-2">
        {bookings.map((booking) => (
          <article key={booking.reference} className="min-w-0 rounded-2xl border border-[#dce4ef] p-5 [overflow-wrap:anywhere]">
            <h3 className="text-xl font-semibold">{booking.student_first_name} · {booking.level}</h3>
            {booking.school_teacher && <p className="mt-1 text-sm font-semibold text-[#1f5bbd]">{booking.teacher_note || "School teacher in training, not a learner"}</p>}
            <p className="mt-1 text-sm text-[#60708a]">{booking.programme.toUpperCase()} {booking.subject === "mathematics" ? "Mathematics" : "Mathematical Literacy"} · {booking.topic}</p>
            <p className="mt-3 flex items-start gap-2 font-semibold text-[#0b2a5b]"><CalendarDays aria-hidden="true" className="mt-1 size-4 shrink-0" />{when(booking.starts_at)}</p>
            <p className="mt-2 flex items-start gap-2 text-sm text-[#60708a]"><Clock3 aria-hidden="true" className="mt-0.5 size-4 shrink-0" />{booking.duration_hours} {booking.duration_hours === 1 ? "hour" : "hours"} · R{booking.amount} · answer by {when(booking.answer_due ?? booking.starts_at)}</p>
            <form action={answerBookingAction} className="mt-5 grid gap-3">
              <input type="hidden" name="reference" value={booking.reference} />
              <ZoomLinkField />
              {recorded && <p className="text-sm text-[#60708a]">This class is recorded. By accepting, you agree to record it in Zoom and upload the video here afterwards.</p>}
              <button type="submit" name="answer" value="accept" className="min-h-12 rounded-full bg-[#0b2a5b] px-6 font-bold text-white hover:bg-[#123d79]">Accept booking</button>
            </form>
            <details className="mt-3 rounded-xl border border-[#dce4ef] p-4">
              <summary className="cursor-pointer font-semibold text-[#ae3232]">Decline and give a reason</summary>
              <form action={answerBookingAction} className="mt-4 grid gap-3">
                <input type="hidden" name="reference" value={booking.reference} />
                <label className="grid gap-2 text-sm font-semibold">Reason
                  <select name="reason" required defaultValue="" className={inputClass}>
                    <option value="" disabled>Choose a reason</option>
                    {reasons.map((reason) => <option key={reason} value={reason}>{reason}</option>)}
                  </select>
                </label>
                <label className="grid gap-2 text-sm font-semibold">Message to the student (optional)
                  <textarea name="reason_details" maxLength={400} rows={2} placeholder="For example, a time that suits you better" className={`${inputClass} py-2`} />
                </label>
                <button type="submit" name="answer" value="decline" className="min-h-11 rounded-full border border-[#ae3232] px-5 font-semibold text-[#ae3232]">Decline booking</button>
              </form>
            </details>
          </article>
        ))}
      </div>
    </section>
  );
}
