import type { Metadata } from "next";
import { HomeworkForm } from "@/components/site/homework-form";
import Link from "next/link";
import { CheckCircle2, Clock3, FileText, RefreshCw, Video } from "lucide-react";
import { Header } from "@/components/site/header";
import { Footer } from "@/components/site/footer";
import { PaymentStatusRefresh } from "@/components/site/payment-status-refresh";
import { requireVerifiedStudent } from "@/lib/auth";
import { getStudentLiveClassBooking, getStudentHomework, type LiveClassBookingStatus } from "@/lib/student-api";

export const dynamic = "force-dynamic";
export const metadata: Metadata = {
  title: "Live Class Booking Confirmation",
  robots: { index: false, follow: false },
};

function value(input: string | string[] | undefined): string {
  return Array.isArray(input) ? input[0] ?? "" : input ?? "";
}

function formatClassTime(input: string): string {
  return new Intl.DateTimeFormat("en-ZA", {
    dateStyle: "full",
    timeStyle: "short",
    timeZone: "Africa/Johannesburg",
  }).format(new Date(input));
}

/** The same class again, so the student only has to choose another tutor or time. */
function bookAgainLink(booking: LiveClassBookingStatus | null): string {
  if (!booking?.programme_code || !booking.subject_code) return "/book-online-live-class";
  const [date, time] = new Intl.DateTimeFormat("sv-SE", {
    dateStyle: "short", timeStyle: "short", timeZone: "Africa/Johannesburg",
  }).format(new Date(booking.starts_at)).split(" ");
  const choices = new URLSearchParams({
    programme: booking.programme_code, subject: booking.subject_code, level: booking.level, topic: booking.topic,
    date, time, hours: String(booking.duration_minutes / 60),
  });
  return `/book-online-live-class?${choices}#choose-tutor-time`;
}

export default async function LiveClassConfirmationPage({
  searchParams,
}: {
  searchParams: Promise<Record<string, string | string[] | undefined>>;
}) {
  const params = await searchParams;
  const reference = value(params.reference).trim();
  await requireVerifiedStudent(
    reference
      ? `/book-online-live-class/confirmation?reference=${encodeURIComponent(reference)}`
      : "/book-online-live-class",
  );

  if (!reference) {
    return (
      <main className="min-h-screen bg-[#f5f7fb]">
        <Header />
        <section className="mx-auto max-w-2xl px-5 py-20 text-center">
          <h1 className="text-4xl font-semibold">Booking reference missing</h1>
          <Link href="/book-online-live-class" className="mt-6 inline-flex rounded-full bg-[#0b2a5b] px-6 py-3 font-bold text-white">
            Return to booking
          </Link>
        </section>
        <Footer />
      </main>
    );
  }

  let booking: Awaited<ReturnType<typeof getStudentLiveClassBooking>> | null = null;
  try {
    booking = await getStudentLiveClassBooking(reference);
  } catch {
    booking = null;
  }

  const confirmed = booking?.status === "confirmed" || booking?.status === "completed";
  const homework = confirmed ? await getStudentHomework(reference).catch(() => null) : null;
  const homeworkNotice = value(params.homework);
  const needsReview = booking?.status === "payment_review";
  const waiting = booking?.status === "requested";
  const declined = booking?.status === "declined";
  const unanswered = booking?.tutor_unanswered === true;
  const failed = booking?.payment_failed === true;
  const processing = booking?.payment_processing === true;
  const ended = declined || booking?.status === "cancelled" || booking?.status === "expired";
  const refunded = ended && Boolean(booking?.refunded_amount);
  const resumableUntil = booking?.payment_resumable_until;
  const accepted = booking?.tutor_accepted === true && Boolean(resumableUntil);
  const heading = confirmed ? "Your Zoom class is confirmed."
    : needsReview ? "Your payment needs booking support."
    : waiting ? "Your booking has been sent to your tutor."
    : declined ? "Your tutor cannot take this class."
    : unanswered ? "Your tutor did not answer in time."
    : refunded ? "Your payment was refunded."
    : failed ? "Your payment did not go through."
    : ended ? "This booking is no longer held."
    : processing ? "PayFast is processing your payment."
    : accepted ? "Your tutor accepted. Pay to confirm your class."
    : "Payment confirmation is being verified.";
  const classRecord = [
    ["Attendance", homework?.attendance],
    ["Score", typeof homework?.score === "number" ? `${homework.score}%` : ""],
    ["Homework", homework?.homework],
  ].filter(([, detail]) => detail);

  return (
    <main className="min-h-screen bg-[#f5f7fb]">
      <Header />
      {booking?.status === "pending_payment" && !accepted && <PaymentStatusRefresh />}
      <section className="mx-auto max-w-2xl px-5 py-14 lg:px-8 lg:py-20">
        <div className="rounded-[2rem] border border-[#dce4ef] bg-white p-7 shadow-[0_25px_75px_rgba(7,21,45,.1)] sm:p-10">
          {confirmed ? (
            <CheckCircle2 className="size-14 text-[#13715f]" />
          ) : (
            <Clock3 className="size-14 text-[#b37a10]" />
          )}
          <p className="eyebrow mt-7">Live class booking</p>
          <h1 className="mt-3 text-4xl font-semibold tracking-[-.045em]">
            {heading}
          </h1>

          {!booking ? (
            <p className="mt-5 text-sm leading-7 text-[#60708a]">
              We could not retrieve this booking yet. If you have just returned from checkout,
              wait a moment and refresh. Access is never granted from a browser redirect alone.
            </p>
          ) : (
            <>
              {needsReview && (
                <p className="mt-5 text-sm leading-7 text-[#60708a]">
                  Your payment was verified after the tutor slot could no longer be reserved. Keep your booking reference and contact us to arrange a new class or a refund. We have not issued a Zoom link for this slot.
                </p>
              )}
              {waiting && (
                <p className="mt-5 text-sm leading-7 text-[#60708a]">
                  {booking.tutor} has been emailed and can accept or decline.{booking.tutor_answer_due && <> The time is held for you until <strong>{formatClassTime(booking.tutor_answer_due)}</strong>.</>} We will email you the answer. You pay only after your tutor accepts.
                </p>
              )}
              {declined && (
                <div className="mt-5 rounded-2xl border border-[#f2d28d] bg-[#fff8e7] p-5 text-sm leading-7 text-[#765314] [overflow-wrap:anywhere]">
                  <p><strong>{booking.tutor}&apos;s reason:</strong> {booking.decline_reason}</p>
                  <p className="mt-2">You have not paid anything. You can book another tutor for the same time, or choose another time.</p>
                </div>
              )}
              {unanswered && (
                <p className="mt-5 text-sm leading-7 text-[#60708a]">
                  You have not paid anything. You can book another tutor for the same time, or choose another time.
                </p>
              )}
              {processing && (
                <p className="mt-5 text-sm leading-7 text-[#60708a]">
                  Some payments, such as an EFT, take longer to clear. Do not pay again. We will email you when PayFast confirms it.
                </p>
              )}
              {failed && (
                <p className="mt-5 text-sm leading-7 text-[#60708a]">
                  PayFast did not complete your payment, so this tutor slot was released. You can book again. If money left your account, contact us with your booking reference first.
                </p>
              )}
              {booking.refunded_amount && (
                <p className="mt-5 text-sm leading-7 text-[#60708a]">
                  We refunded R{booking.refunded_amount} through PayFast. It can take a few days to show in your account.{refunded && " This class is closed and you can book again."}
                </p>
              )}
              {ended && !declined && !unanswered && !failed && !refunded && (
                <p className="mt-5 text-sm leading-7 text-[#60708a]">
                  No payment was confirmed in time, so this tutor slot was released. If money left your account, contact us with your booking reference.
                </p>
              )}
              {resumableUntil && value(params.checkout) === "unavailable" && (
                <p role="alert" className="mt-6 rounded-2xl bg-red-50 p-4 text-sm leading-7 text-red-800">
                  The payment page could not be opened just now and nothing was charged. Try again in a moment, or contact us with your booking reference.
                </p>
              )}
              {resumableUntil && (
                <div className="mt-6 rounded-2xl border border-[#f2d28d] bg-[#fff8e7] p-5 text-sm leading-7 text-[#765314]">
                  <p>
                    <strong>{accepted ? "Your time is waiting." : "Left before paying?"}</strong> Your tutor slot is held until {formatClassTime(resumableUntil)}.
                    If you have already paid, do not pay again. Wait a moment and refresh this page.
                  </p>
                  <Link
                    href={`/book-online-live-class/checkout?resume=${encodeURIComponent(reference)}`}
                    prefetch={false}
                    className="mt-4 flex min-h-12 w-full items-center justify-center rounded-full bg-[#0b2a5b] px-6 py-3 font-bold text-white"
                  >
                    Continue to payment
                  </Link>
                </div>
              )}
              <dl className="mt-7 grid gap-4 rounded-2xl bg-[#f7f9fc] p-5 text-sm [overflow-wrap:anywhere]">
                <div><dt className="font-semibold">Booking reference</dt><dd className="mt-1 font-mono text-[#60708a]">{booking.booking_reference}</dd></div>
                <div><dt className="font-semibold">Status</dt><dd className="mt-1 capitalize text-[#60708a]">{waiting ? "Waiting for tutor" : booking.status.replaceAll("_", " ")}</dd></div>
                <div><dt className="font-semibold">Tutor</dt><dd className="mt-1 text-[#60708a]">{booking.tutor}</dd></div>
                <div><dt className="font-semibold">Class</dt><dd className="mt-1 text-[#60708a]">{booking.programme} · {booking.subject} · {booking.level}</dd></div>
                <div><dt className="font-semibold">Topic</dt><dd className="mt-1 text-[#60708a]">{booking.topic}</dd></div>
                <div><dt className="font-semibold">Date and time</dt><dd className="mt-1 text-[#60708a]">{formatClassTime(booking.starts_at)} to {formatClassTime(booking.ends_at)}</dd></div>
                <div><dt className="font-semibold">Duration</dt><dd className="mt-1 text-[#60708a]">{booking.duration_minutes / 60} hour(s)</dd></div>
                <div><dt className="font-semibold">Amount</dt><dd className="mt-1 text-[#60708a]">R{booking.amount}</dd></div>
                {booking.invoice_number && <div><dt className="font-semibold">Invoice</dt><dd className="mt-1 text-[#60708a]">{booking.invoice_number}</dd></div>}
              </dl>

              {confirmed && booking.zoom_join_url && (
                <a
                  href={booking.zoom_join_url}
                  target="_blank"
                  rel="noreferrer"
                  className="mt-6 flex min-h-12 w-full items-center justify-center gap-2 rounded-full bg-[#0b2a5b] px-6 py-3 font-bold text-white"
                >
                  <Video className="size-4" /> Open Zoom class
                </a>
              )}

              {booking.will_be_recorded && (
                <section className="mt-6 rounded-2xl border border-[#dce4ef] p-5" aria-labelledby="class-recording-title">
                  <h2 id="class-recording-title" className="text-xl font-semibold">Class recording</h2>
                  {booking.recordings?.length ? (
                    <div className="mt-3 flex flex-wrap gap-3">
                      {booking.recordings.map((recording, index) => (
                        <a key={recording.id} href={`/api/class-recordings/${encodeURIComponent(reference)}/${recording.id}`} target="_blank" rel="noreferrer"
                          className="inline-flex min-h-11 items-center gap-2 rounded-full bg-[#0b2a5b] px-5 text-sm font-bold text-white">
                          <Video aria-hidden="true" className="size-4" /> Watch {booking?.recordings?.length === 1 ? "your class" : `part ${index + 1}`}
                        </a>
                      ))}
                    </div>
                  ) : (
                    <p className="mt-2 text-sm leading-6 text-[#60708a]">Your tutor records this class. You can watch the video here after they upload it.</p>
                  )}
                </section>
              )}

              {classRecord.length > 0 && (
                <section className="mt-6 rounded-2xl border border-[#dce4ef] p-5" aria-labelledby="class-record-title">
                  <h2 id="class-record-title" className="text-xl font-semibold">Your class record</h2>
                  <dl className="mt-3 grid gap-3 text-sm sm:grid-cols-3">
                    {classRecord.map(([label, detail]) => (
                      <div key={label}><dt className="font-semibold">{label}</dt><dd className="mt-1 text-[#60708a]">{detail}</dd></div>
                    ))}
                  </dl>
                </section>
              )}

              {homework?.assigned && <section className="mt-6 rounded-2xl border border-[#dce4ef] p-5" aria-labelledby="homework-title">
                <h2 id="homework-title" className="text-xl font-semibold">Your homework</h2>
                {homeworkNotice === "saved" && <p role="status" className="mt-2 text-sm text-[#13715f]">Homework uploaded successfully.</p>}
                {homeworkNotice === "failed" && <p role="alert" className="mt-2 text-sm text-[#9b2525]">Upload could not be confirmed. Refresh and check your submission before retrying.</p>}
                {homework.submitted ? <p className="mt-3 break-all text-sm">Submitted: {homework.filename}</p> :
                  <HomeworkForm reference={reference} />}
              </section>}
              {confirmed && booking.invoice_ready && booking.invoice_number && (
                <a
                  href={`/book-online-live-class/invoice?reference=${encodeURIComponent(reference)}`}
                  className="mt-4 flex min-h-12 w-full items-center justify-center gap-2 rounded-full border border-[#b7c5d8] px-6 py-3 font-bold text-[#0b2a5b]"
                >
                  <FileText className="size-4" /> Download invoice PDF
                </a>
              )}

              {confirmed && (
                <div className="mt-5 grid gap-3 text-sm leading-7 text-[#60708a]">
                  <p className="flex items-start gap-2"><FileText className="mt-1 size-4 shrink-0 text-[#1f5bbd]" />{booking.invoice_ready ? "We sent your confirmation email and invoice to your registered email address." : "Your confirmation email and invoice are on their way to your registered email address."}</p>
                  <p className="flex items-start gap-2"><Clock3 className="mt-1 size-4 shrink-0 text-[#1f5bbd]" />A reminder is sent approximately 30 minutes before the class starts.</p>
                </div>
              )}
            </>
          )}

          {ended && (
            <Link
              href={bookAgainLink(booking)}
              className="mt-6 flex min-h-12 w-full items-center justify-center rounded-full bg-[#0b2a5b] px-6 py-3 font-bold text-white"
            >
              {declined || unanswered ? "Choose another tutor or time" : "Choose another time"}
            </Link>
          )}
          {!confirmed && !ended && (
            <Link
              href={`/book-online-live-class/confirmation?reference=${encodeURIComponent(reference)}`}
              className="mt-6 flex min-h-12 w-full items-center justify-center gap-2 rounded-full border border-[#b7c5d8] px-6 py-3 font-bold text-[#0b2a5b]"
            >
              <RefreshCw className="size-4" /> {waiting ? "Check for an answer" : "Refresh payment status"}
            </Link>
          )}
        </div>
      </section>
      <Footer />
    </main>
  );
}
