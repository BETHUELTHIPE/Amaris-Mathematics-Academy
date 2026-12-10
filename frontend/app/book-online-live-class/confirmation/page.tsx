import type { Metadata } from "next";
import Link from "next/link";
import { CheckCircle2, Clock3, FileText, RefreshCw, Video } from "lucide-react";
import { Header } from "@/components/site/header";
import { Footer } from "@/components/site/footer";
import { requireVerifiedStudent } from "@/lib/auth";
import { getStudentLiveClassBooking, getStudentHomework } from "@/lib/student-api";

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

  return (
    <main className="min-h-screen bg-[#f5f7fb]">
      <Header />
      <section className="mx-auto max-w-2xl px-5 py-14 lg:px-8 lg:py-20">
        <div className="rounded-[2rem] border border-[#dce4ef] bg-white p-7 shadow-[0_25px_75px_rgba(7,21,45,.1)] sm:p-10">
          {confirmed ? (
            <CheckCircle2 className="size-14 text-[#13715f]" />
          ) : (
            <Clock3 className="size-14 text-[#b37a10]" />
          )}
          <p className="eyebrow mt-7">Live class booking</p>
          <h1 className="mt-3 text-4xl font-semibold tracking-[-.045em]">
            {confirmed ? "Your Zoom class is confirmed." : needsReview ? "Your payment needs booking support." : "Payment confirmation is being verified."}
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
              <dl className="mt-7 grid gap-4 rounded-2xl bg-[#f7f9fc] p-5 text-sm [overflow-wrap:anywhere]">
                <div><dt className="font-semibold">Booking reference</dt><dd className="mt-1 font-mono text-[#60708a]">{booking.booking_reference}</dd></div>
                <div><dt className="font-semibold">Status</dt><dd className="mt-1 capitalize text-[#60708a]">{booking.status.replaceAll("_", " ")}</dd></div>
                <div><dt className="font-semibold">Tutor</dt><dd className="mt-1 text-[#60708a]">{booking.tutor}</dd></div>
                <div><dt className="font-semibold">Class</dt><dd className="mt-1 text-[#60708a]">{booking.programme} · {booking.subject} · {booking.level}</dd></div>
                <div><dt className="font-semibold">Topic</dt><dd className="mt-1 text-[#60708a]">{booking.topic}</dd></div>
                <div><dt className="font-semibold">Date and time</dt><dd className="mt-1 text-[#60708a]">{formatClassTime(booking.starts_at)} to {formatClassTime(booking.ends_at)}</dd></div>
                <div><dt className="font-semibold">Duration</dt><dd className="mt-1 text-[#60708a]">{booking.duration_minutes / 60} hour(s)</dd></div>
                <div><dt className="font-semibold">Amount</dt><dd className="mt-1 text-[#60708a]">R{booking.amount}</dd></div>
                {booking.invoice_number && <div><dt className="font-semibold">Invoice</dt><dd className="mt-1 text-[#60708a]">{booking.invoice_number}</dd></div>}
              </dl>

              {booking.status === "confirmed" && booking.reschedule_requests_enabled && (
                <Link href={`/book-online-live-class/reschedule?reference=${encodeURIComponent(reference)}`}
                  className="mt-4 flex min-h-11 w-full items-center justify-center rounded-full border border-[#b7c5d8] px-4 py-2 text-center text-sm font-bold text-[#0b2a5b]">
                  Request a new class time
                </Link>
              )}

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

              {homework?.assigned && <section className="mt-6 rounded-2xl border border-[#dce4ef] p-5" aria-labelledby="homework-title">
                <h2 id="homework-title" className="text-xl font-semibold">Your homework</h2>
                {homeworkNotice === "saved" && <p role="status" className="mt-2 text-sm text-[#13715f]">Homework uploaded successfully.</p>}
                {homeworkNotice === "failed" && <p role="alert" className="mt-2 text-sm text-[#9b2525]">Upload could not be confirmed. Refresh and check your submission before retrying.</p>}
                {homework.submitted ? <p className="mt-3 break-all text-sm">Submitted: {homework.filename}</p> :
                  <form method="post" encType="multipart/form-data" action={`/api/homework/${encodeURIComponent(reference)}`} className="mt-3 grid gap-3">
                    <label className="grid gap-2 text-sm">Choose your completed work (PDF, DOCX, XLSX, PPTX or TXT, up to 10 MB)
                      <input type="file" name="file" accept=".pdf,.docx,.xlsx,.pptx,.txt" required className="w-full min-w-0 rounded border p-2" />
                    </label>
                    <button className="min-h-11 rounded-full bg-[#0b2a5b] px-5 font-semibold text-white" type="submit">Submit homework privately</button>
                  </form>}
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
                  <p className="flex items-start gap-2"><FileText className="mt-1 size-4 shrink-0 text-[#1f5bbd]" />A confirmation email and invoice are queued for your registered email address.</p>
                  <p className="flex items-start gap-2"><Clock3 className="mt-1 size-4 shrink-0 text-[#1f5bbd]" />A reminder is sent approximately 30 minutes before the class starts.</p>
                </div>
              )}
            </>
          )}

          {!confirmed && (
            <Link
              href={`/book-online-live-class/confirmation?reference=${encodeURIComponent(reference)}`}
              className="mt-6 flex min-h-12 w-full items-center justify-center gap-2 rounded-full border border-[#b7c5d8] px-6 py-3 font-bold text-[#0b2a5b]"
            >
              <RefreshCw className="size-4" /> Refresh payment status
            </Link>
          )}
        </div>
      </section>
      <Footer />
    </main>
  );
}
