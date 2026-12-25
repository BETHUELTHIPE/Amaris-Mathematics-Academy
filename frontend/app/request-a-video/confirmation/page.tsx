import type { Metadata } from "next";
import Link from "next/link";
import { CheckCircle2, Clock3, FileText, RefreshCw, Video } from "lucide-react";
import { Footer } from "@/components/site/footer";
import { Header } from "@/components/site/header";
import { PaymentStatusRefresh } from "@/components/site/payment-status-refresh";
import { requireVerifiedStudent } from "@/lib/auth";
import { getStudentVideoRequest } from "@/lib/student-api";

export const dynamic = "force-dynamic";
export const metadata: Metadata = {
  title: "Video Request Status",
  robots: { index: false, follow: false },
};

function value(input: string | string[] | undefined): string {
  return Array.isArray(input) ? input[0] ?? "" : input ?? "";
}

function formatTime(input: string): string {
  return new Intl.DateTimeFormat("en-ZA", {
    dateStyle: "full", timeStyle: "short", timeZone: "Africa/Johannesburg",
  }).format(new Date(input));
}

export default async function VideoRequestConfirmationPage({
  searchParams,
}: {
  searchParams: Promise<Record<string, string | string[] | undefined>>;
}) {
  const params = await searchParams;
  const reference = value(params.reference).trim();
  await requireVerifiedStudent(
    reference
      ? `/request-a-video/confirmation?reference=${encodeURIComponent(reference)}`
      : "/request-a-video",
  );
  let item: Awaited<ReturnType<typeof getStudentVideoRequest>> | null = null;
  if (reference) {
    try {
      item = await getStudentVideoRequest(reference);
    } catch {
      item = null;
    }
  }
  const ended = item?.status === "cancelled";
  const refunded = ended && Boolean(item?.refunded_amount);
  const paid = Boolean(item?.ticket_number) && !ended;
  const resumableUntil = item?.payment_resumable_until;
  const needsReview = item?.status === "payment_review";
  const failed = item?.payment_failed === true;
  const processing = item?.payment_processing === true;
  const ready = item?.status === "ready" && item.video;

  return (
    <main className="min-h-screen bg-[#f5f7fb]">
      <Header />
      {item?.status === "pending_payment" && <PaymentStatusRefresh />}
      <section className="mx-auto max-w-3xl px-5 py-14 lg:px-8 lg:py-20">
        <div className="rounded-[2rem] border border-[#dce4ef] bg-white p-7 shadow-[0_25px_75px_rgba(7,21,45,.1)] sm:p-10">
          {paid ? <CheckCircle2 className="size-14 text-[#13715f]" /> : <Clock3 className="size-14 text-[#b37a10]" />}
          <p className="eyebrow mt-7">Requested video</p>
          <h1 className="mt-3 text-4xl font-semibold tracking-[-.045em]">
            {ready ? "Your requested video is ready." : paid ? "Your paid request is being prepared."
              : needsReview ? "Your payment needs our support team."
              : refunded ? "Your payment was refunded."
              : failed ? "Your payment did not go through."
              : ended ? item?.ticket_number ? "This request was cancelled." : "This request was not paid."
              : processing ? "PayFast is processing your payment."
              : "Payment confirmation is being verified."}
          </h1>

          {!item ? (
            <p className="mt-5 text-sm leading-7 text-[#60708a]">We could not retrieve this request yet. If you have just returned from PayFast, wait a moment and refresh. A browser redirect alone never places a request in the paid queue.</p>
          ) : (
            <>
              {needsReview && (
                <p className="mt-5 text-sm leading-7 text-[#60708a]">
                  PayFast confirmed your payment after this request had closed. Do not pay again. Contact us with your reference and we will prepare your video or refund you.
                </p>
              )}
              {processing && (
                <p className="mt-5 text-sm leading-7 text-[#60708a]">
                  Some payments, such as an EFT, take longer to clear. Do not pay again. We will email you when PayFast confirms it.
                </p>
              )}
              {failed && (
                <p className="mt-5 text-sm leading-7 text-[#60708a]">
                  PayFast did not complete your payment, so this request was closed. You can send it again. If money left your account, contact us with your reference first.
                </p>
              )}
              {item.refunded_amount && (
                <p className="mt-5 text-sm leading-7 text-[#60708a]">
                  We refunded R{item.refunded_amount} through PayFast. It can take a few days to show in your account.{refunded && " This request is closed and you can send a new one."}
                </p>
              )}
              {ended && !failed && !refunded && !item.ticket_number && (
                <p className="mt-5 text-sm leading-7 text-[#60708a]">
                  No payment was confirmed for this request, so it was closed. You can send a new one. If money left your account, contact us with your reference.
                </p>
              )}
              {resumableUntil && value(params.checkout) === "unavailable" && (
                <p role="alert" className="mt-6 rounded-2xl bg-red-50 p-4 text-sm leading-7 text-red-800">
                  The payment page could not be opened just now and nothing was charged. Try again in a moment, or contact us with your reference.
                </p>
              )}
              {resumableUntil && (
                <div className="mt-6 rounded-2xl border border-[#f2d28d] bg-[#fff8e7] p-5 text-sm leading-7 text-[#765314]">
                  <p>
                    <strong>Left before paying?</strong> Your request and documents are kept until {formatTime(resumableUntil)}.
                    If you have already paid, do not pay again. This page updates by itself.
                  </p>
                  <Link
                    href={`/request-a-video/checkout?reference=${encodeURIComponent(reference)}`}
                    prefetch={false}
                    className="mt-4 flex min-h-12 w-full items-center justify-center rounded-full bg-[#0b2a5b] px-6 py-3 font-bold text-white"
                  >
                    Continue to payment
                  </Link>
                </div>
              )}
              <dl className="mt-7 grid gap-4 rounded-2xl bg-[#f7f9fc] p-5 text-sm [overflow-wrap:anywhere] sm:grid-cols-2">
                <div><dt className="font-semibold">Reference</dt><dd className="mt-1 break-all font-mono text-[#60708a]">{item.request_reference}</dd></div>
                <div><dt className="font-semibold">Ticket</dt><dd className="mt-1 font-mono text-[#60708a]">{item.ticket_number ?? "Issued after verification"}</dd></div>
                <div><dt className="font-semibold">Status</dt><dd className="mt-1 text-[#60708a]">{item.status_label}</dd></div>
                <div><dt className="font-semibold">Package</dt><dd className="mt-1 text-[#60708a]">{item.request_type_label}</dd></div>
                <div><dt className="font-semibold">Topic</dt><dd className="mt-1 text-[#60708a]">{item.topic}</dd></div>
                <div><dt className="font-semibold">Tutor</dt><dd className="mt-1 text-[#60708a]">{item.tutor}</dd></div>
                <div><dt className="font-semibold">Queue</dt><dd className="mt-1 text-[#60708a]">{item.queue_position ? `Position ${item.queue_position} · ${item.requests_ahead} ahead` : "Not in the active queue"}</dd></div>
                <div><dt className="font-semibold">Estimated window</dt><dd className="mt-1 text-[#60708a]">{item.estimated_ready_from && item.estimated_ready_to ? `${item.estimated_ready_from} to ${item.estimated_ready_to}` : "Updated as work progresses"}</dd></div>
              </dl>

              {ready && item.video?.provider === "youtube" && item.video.youtube_video_id && (
                <div className="mt-7 overflow-hidden rounded-2xl bg-black">
                  <iframe
                    className="aspect-video w-full"
                    src={`https://www.youtube-nocookie.com/embed/${item.video.youtube_video_id}?rel=0`}
                    title={`Requested lesson: ${item.topic}`}
                    allow="accelerometer; autoplay; encrypted-media; gyroscope; picture-in-picture"
                    allowFullScreen
                    referrerPolicy="strict-origin-when-cross-origin"
                  />
                </div>
              )}
              {ready && item.video?.provider === "vimeo" && item.video.playback_url && (
                <div className="mt-7 overflow-hidden rounded-2xl bg-black">
                  <iframe
                    className="aspect-video w-full"
                    src={item.video.playback_url}
                    title={`Requested lesson: ${item.topic}`}
                    allow="fullscreen; picture-in-picture"
                    allowFullScreen
                    referrerPolicy="strict-origin-when-cross-origin"
                  />
                </div>
              )}
              {ready && item.video?.provider === "s3" && item.video.playback_url && (
                <video
                  aria-label={`Requested lesson: ${item.topic}`}
                  className="mt-7 aspect-video w-full rounded-2xl bg-black"
                  src={item.video.playback_url}
                  controls
                  controlsList="nodownload"
                  playsInline
                  preload="metadata"
                />
              )}
              {ready && item.video?.provider === "direct" && (
                <video className="mt-7 aspect-video w-full rounded-2xl bg-black" controls controlsList="nodownload" preload="metadata">
                  <source src={`/request-a-video/video?reference=${encodeURIComponent(reference)}`} type="video/mp4" />
                </video>
              )}

              {item.invoice_ready && item.invoice_number && (
                <a href={`/request-a-video/invoice?reference=${encodeURIComponent(reference)}`} className="mt-6 flex min-h-12 w-full items-center justify-center gap-2 rounded-full border border-[#b7c5d8] px-6 py-3 font-bold text-[#0b2a5b]">
                  <FileText className="size-4" /> Download invoice PDF
                </a>
              )}
            </>
          )}

          {!ready && !ended && reference && (
            <Link href={`/request-a-video/confirmation?reference=${encodeURIComponent(reference)}`} className="mt-6 flex min-h-12 w-full items-center justify-center gap-2 rounded-full bg-[#0b2a5b] px-6 py-3 font-bold text-white">
              <RefreshCw className="size-4" /> Refresh request status
            </Link>
          )}
          <Link href="/request-a-video" className="mt-3 flex min-h-11 w-full items-center justify-center gap-2 rounded-full px-5 font-semibold text-[#1f5bbd]">
            <Video className="size-4" /> Request another video
          </Link>
        </div>
      </section>
      <Footer />
    </main>
  );
}

