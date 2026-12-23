import type { Metadata } from "next";
import { RecoveryPage } from "@/components/site/recovery-page";
import { experienceRecoveryDefinitions } from "@/lib/recovery";

export const dynamic = "force-dynamic";
export const metadata: Metadata = { title: "Payment Failed", robots: { index: false, follow: false } };
export default async function PaymentFailedPage({ searchParams }: {
  searchParams: Promise<{ reason?: string | string[] }>;
}) {
  const notStarted = (await searchParams).reason === "checkout-unavailable";
  return <RecoveryPage definition={experienceRecoveryDefinitions[notStarted ? "checkout-unavailable" : "payment-failed"]} />;
}
