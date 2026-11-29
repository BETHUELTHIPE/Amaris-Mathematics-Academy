import type { Metadata } from "next";
import Link from "next/link";
import { CheckCircle2, RefreshCw } from "lucide-react";
import { Header } from "@/components/site/header";
import { Footer } from "@/components/site/footer";
import { RecoveryPage } from "@/components/site/recovery-page";
import { getStudentIdentity } from "@/lib/auth";
import { experienceRecoveryDefinitions } from "@/lib/recovery";
import { getStudentPaymentStatus, type PaymentStatus } from "@/lib/student-api";

export const dynamic = "force-dynamic";
export const metadata: Metadata = {
  title: "Payment Status",
  robots: { index: false, follow: false },
};

const referencePattern = /^[A-Za-z0-9_-]{4,100}$/;

function value(input: string | string[] | undefined): string {
  return Array.isArray(input) ? input[0] ?? "" : input ?? "";
}

export default async function PaymentPendingPage({
  searchParams,
}: {
  searchParams: Promise<Record<string, string | string[] | undefined>>;
}) {
  const params = await searchParams;
  const reference = value(params.reference).trim();

  // The browser redirect from PayFast never grants access. Status is read from the
  // backend, which only changes after the verified server-to-server notification.
  let status: PaymentStatus | null = null;
  if (referencePattern.test(reference) && (await getStudentIdentity())) {
    try {
      status = await getStudentPaymentStatus(reference);
    } catch {
      status = null;
    }
  }

  if (status?.status === "paid") {
    return (
      <main className="min-h-screen bg-[#f5f7fb]">
        <Header />
        <section className="mx-auto max-w-2xl px-5 py-14 lg:px-8 lg:py-20">
          <div className="rounded-[2rem] border border-[#dce4ef] bg-white p-7 shadow-[0_25px_75px_rgba(7,21,45,.1)] sm:p-10">
            <CheckCircle2 className="size-14 text-[#13715f]" />
            <p className="eyebrow mt-7">Payment confirmed</p>
            <h1 className="mt-3 text-4xl font-semibold tracking-[-.045em]">Your payment was verified.</h1>
            <p className="mt-4 text-sm leading-7 text-[#60708a]">
              Payment reference <span className="font-mono font-semibold text-[#263852]">{status.payment_reference}</span>.
              Your course access is now active.
            </p>
            <Link
              href="/dashboard"
              className="mt-7 flex min-h-12 w-full items-center justify-center rounded-full bg-[#0b2a5b] px-6 py-3 font-bold text-white"
            >
              Go to my courses
            </Link>
            <Link
              href="/dashboard/orders"
              className="mt-3 flex min-h-12 w-full items-center justify-center rounded-full border border-[#b7c5d8] px-6 py-3 font-bold text-[#0b2a5b]"
            >
              View orders &amp; payments
            </Link>
          </div>
        </section>
        <Footer />
      </main>
    );
  }

  if (status && (status.status === "failed" || status.status === "cancelled")) {
    return (
      <main className="min-h-screen bg-[#f5f7fb]">
        <Header />
        <section className="mx-auto max-w-2xl px-5 py-14 lg:px-8 lg:py-20">
          <div className="rounded-[2rem] border border-[#dce4ef] bg-white p-7 sm:p-10">
            <p className="eyebrow">Payment {status.status}</p>
            <h1 className="mt-3 text-4xl font-semibold tracking-[-.045em]">This payment did not complete.</h1>
            <p className="mt-4 text-sm leading-7 text-[#60708a]">
              Reference <span className="font-mono font-semibold text-[#263852]">{status.payment_reference}</span>.
              You have not been charged for access. You can try again from the course page.
            </p>
            <Link
              href={`/courses/${status.course_slug}`}
              className="mt-7 flex min-h-12 w-full items-center justify-center rounded-full bg-[#0b2a5b] px-6 py-3 font-bold text-white"
            >
              Back to course
            </Link>
          </div>
        </section>
        <Footer />
      </main>
    );
  }

  return (
    <>
      <RecoveryPage definition={experienceRecoveryDefinitions["payment-pending"]} />
      {referencePattern.test(reference) && (
        <div className="bg-[#f5f7fb] pb-12 text-center">
          <Link
            href={`/payments/pending?reference=${encodeURIComponent(reference)}`}
            className="inline-flex min-h-12 items-center justify-center gap-2 rounded-full border border-[#b7c5d8] px-6 py-3 font-bold text-[#0b2a5b]"
          >
            <RefreshCw className="size-4" /> Refresh payment status
          </Link>
        </div>
      )}
    </>
  );
}
