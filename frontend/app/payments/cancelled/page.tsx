import type { Metadata } from "next";
import { RecoveryPage } from "@/components/site/recovery-page";
import { experienceRecoveryDefinitions } from "@/lib/recovery";

export const dynamic = "force-dynamic";
export const metadata: Metadata = { title: "Payment Cancelled", robots: { index: false, follow: false } };
export default async function PaymentCancelledPage({ searchParams }: {
  searchParams: Promise<{ reference?: string | string[] }>;
}) {
  const { reference } = await searchParams;
  // Live class bookings hold a tutor slot for a short time, so lead back to the unpaid booking.
  if (typeof reference === "string" && /^LCB-[A-Za-z0-9_-]{8,64}$/.test(reference)) {
    return <RecoveryPage definition={{
      ...experienceRecoveryDefinitions["payment-cancelled"],
      reassurance: "Your tutor slot is held for a short time. You can continue to payment while the hold lasts.",
      primaryAction: {
        label: "Return to my booking",
        href: `/book-online-live-class/confirmation?reference=${encodeURIComponent(reference)}`,
      },
    }} />;
  }
  // A video request keeps its details and documents until it expires, so nothing has to be typed again.
  if (typeof reference === "string" && /^VRQ-[A-Za-z0-9_-]{8,64}$/.test(reference)) {
    return <RecoveryPage definition={{
      ...experienceRecoveryDefinitions["payment-cancelled"],
      reassurance: "Your video request and documents are kept for 24 hours. You can still pay for it.",
      primaryAction: {
        label: "Return to my request",
        href: `/request-a-video/confirmation?reference=${encodeURIComponent(reference)}`,
      },
    }} />;
  }
  return <RecoveryPage definition={experienceRecoveryDefinitions["payment-cancelled"]} />;
}
