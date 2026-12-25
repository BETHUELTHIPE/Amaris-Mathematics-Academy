import type { Metadata } from "next";
import Link from "next/link";
import { redirect } from "next/navigation";
import { ArrowLeft } from "lucide-react";
import { Footer } from "@/components/site/footer";
import { Header } from "@/components/site/header";
import { PayFastHostedCheckout } from "@/components/site/payfast-hosted-checkout";
import { requireVerifiedStudent } from "@/lib/auth";
import { resumeStudentVideoRequestCheckout } from "@/lib/student-api";

export const dynamic = "force-dynamic";
export const metadata: Metadata = {
  title: "Video Request Checkout",
  robots: { index: false, follow: false },
};

/** Pay for a video request that was sent earlier but not paid. */
export default async function VideoRequestCheckoutPage({ searchParams }: {
  searchParams: Promise<{ reference?: string | string[] }>;
}) {
  const { reference } = await searchParams;
  if (typeof reference !== "string" || !/^VRQ-[A-Za-z0-9_-]{8,64}$/.test(reference)) redirect("/request-a-video");
  await requireVerifiedStudent(`/request-a-video/checkout?reference=${encodeURIComponent(reference)}`);
  const status = `/request-a-video/confirmation?reference=${encodeURIComponent(reference)}`;

  let checkout: Awaited<ReturnType<typeof resumeStudentVideoRequestCheckout>>;
  try {
    checkout = await resumeStudentVideoRequestCheckout(reference);
  } catch {
    // The status page explains whether the request ended or the payment is already in.
    redirect(`${status}&checkout=unavailable`);
  }
  const { request } = checkout;

  return (
    <main className="min-h-screen bg-[#f5f7fb]">
      <Header />
      <section className="mx-auto max-w-2xl px-5 py-14 lg:px-8 lg:py-20">
        <Link href={status} className="inline-flex min-h-11 items-center gap-2 text-sm font-semibold text-[#1f5bbd]">
          <ArrowLeft className="size-4" /> Back to my request
        </Link>
        <div className="mt-5 rounded-[2rem] border border-[#dce4ef] bg-white p-7 shadow-[0_25px_75px_rgba(7,21,45,.1)] sm:p-10">
          <p className="eyebrow">Secure checkout</p>
          <h1 className="mt-3 text-4xl font-semibold tracking-[-.045em]">Pay for your video</h1>
          <dl className="mt-7 grid gap-4 rounded-2xl bg-[#f7f9fc] p-5 text-sm [overflow-wrap:anywhere]">
            <div><dt className="font-semibold">Package</dt><dd className="mt-1 text-[#60708a]">{request.request_type}</dd></div>
            <div><dt className="font-semibold">Topic</dt><dd className="mt-1 text-[#60708a]">{request.topic}</dd></div>
            <div><dt className="font-semibold">Programme</dt><dd className="mt-1 text-[#60708a]">{request.programme} · {request.subject} · {request.level}</dd></div>
            <div><dt className="font-semibold">Amount</dt><dd className="mt-1 text-xl font-bold text-[#0b2a5b]">R{request.amount}</dd></div>
            <div><dt className="font-semibold">Reference</dt><dd className="mt-1 break-all font-mono text-[#60708a]">{checkout.request_reference}</dd></div>
          </dl>
          {checkout.gateway_url.includes("sandbox.payfast.co.za") && (
            <div className="mt-5 rounded-xl border border-[#f2d28d] bg-[#fff8e7] p-4 text-sm text-[#765314]">
              Sandbox mode is active. No real money is charged.
            </div>
          )}
          <PayFastHostedCheckout checkout={checkout} buttonLabel={`Pay R${request.amount} with PayFast`} />
        </div>
      </section>
      <Footer />
    </main>
  );
}
