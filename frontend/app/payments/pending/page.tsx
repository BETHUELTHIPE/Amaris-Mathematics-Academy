import type { Metadata } from "next";
import Link from "next/link";
import { CheckCircle2 } from "lucide-react";
import { Footer } from "@/components/site/footer";
import { Header } from "@/components/site/header";
import { PaymentStatusRefresh } from "@/components/site/payment-status-refresh";
import { RecoveryPage } from "@/components/site/recovery-page";
import { getStudentIdentity } from "@/lib/auth";
import { experienceRecoveryDefinitions } from "@/lib/recovery";
import { getStudentPaymentStatus, type StudentPaymentStatus } from "@/lib/student-api";

export const dynamic = "force-dynamic";
export const metadata: Metadata = { title: "Payment Status", robots: { index: false, follow: false } };

// PayFast returns every student here, often after its verified notification has
// already arrived. Only the server's own payment record decides what is shown.
async function paymentStatus(reference: string): Promise<StudentPaymentStatus | "signed-out" | null> {
  const student = await getStudentIdentity();
  if (!student?.emailVerified) return "signed-out";
  try {
    return await getStudentPaymentStatus(reference);
  } catch {
    return null;
  }
}

export default async function PaymentPendingPage({ searchParams }: {
  searchParams: Promise<{ reference?: string | string[] }>;
}) {
  const { reference } = await searchParams;
  const known = typeof reference === "string" && /^[A-Za-z0-9_-]{1,90}(?:\.\d{1,5})?$/.test(reference);
  const payment = known ? await paymentStatus(reference) : null;
  if (payment === "signed-out") {
    const definition = experienceRecoveryDefinitions["payment-signed-out"];
    const next = encodeURIComponent(`/payments/pending?reference=${reference}`);
    return <RecoveryPage definition={{ ...definition, primaryAction: { ...definition.primaryAction, href: `/login?next=${next}` } }} />;
  }
  if (payment?.needs_review) return <RecoveryPage definition={experienceRecoveryDefinitions["payment-review"]} />;
  if (payment && payment.status !== "paid" && payment.refunded_amount) {
    const definition = experienceRecoveryDefinitions["payment-refunded"];
    return <RecoveryPage definition={{ ...definition, message: `We returned R${payment.refunded_amount} through PayFast, so this course order is closed.` }} />;
  }
  if (payment?.status === "failed" || payment?.status === "cancelled") {
    return <RecoveryPage definition={{
      ...experienceRecoveryDefinitions["payment-failed"],
      reassurance: "You can try again. If money left your account, contact us with your payment reference first.",
      primaryAction: { label: "Try to pay again", href: `/checkout/${encodeURIComponent(payment.course_slug)}` },
      secondaryAction: { label: "View my orders", href: "/dashboard/orders" },
    }} />;
  }
  if (payment?.status !== "paid") {
    return <>
      {known && <PaymentStatusRefresh />}
      <RecoveryPage definition={experienceRecoveryDefinitions[payment?.processing ? "payment-processing" : "payment-pending"]} />
    </>;
  }
  return <main className="graph-page min-h-screen bg-[#f5f7fb]">
    <Header />
    <section className="mx-auto max-w-2xl px-5 py-14 lg:px-8 lg:py-20">
      <div className="rounded-[2rem] border border-[#dce4ef] bg-white p-7 shadow-[0_25px_75px_rgba(7,21,45,.1)] sm:p-10">
        <CheckCircle2 aria-hidden="true" className="size-14 text-[#13715f]" />
        <p className="eyebrow mt-7">Payment confirmed</p>
        <h1 className="mt-3 text-4xl font-semibold tracking-[-.045em]">Your course is ready.</h1>
        <p className="mt-5 text-sm leading-7 text-[#60708a]">PayFast confirmed your payment and <strong>{payment.course_title}</strong> is now open. We are emailing you a confirmation. Your invoice is under Orders &amp; payments.</p>
        <div className="mt-7 flex flex-col gap-3 sm:flex-row">
          <Link href="/dashboard" className="flex min-h-12 items-center justify-center rounded-full bg-[#0b2a5b] px-6 py-3 font-bold text-white">Start learning</Link>
          <Link href="/dashboard/orders" className="flex min-h-12 items-center justify-center rounded-full border border-[#b7c5d8] px-6 py-3 font-bold text-[#0b2a5b]">View my orders</Link>
        </div>
      </div>
    </section>
    <Footer />
  </main>;
}
