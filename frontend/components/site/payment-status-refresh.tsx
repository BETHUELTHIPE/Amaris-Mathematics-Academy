"use client";

import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";

const CHECK_EVERY_MS = 5_000;
const CHECKS = 24;

/** PayFast confirms a payment a few seconds after the student returns, so look again for two minutes. */
export function PaymentStatusRefresh() {
  const router = useRouter();
  const [stopped, setStopped] = useState(false);
  useEffect(() => {
    let checks = 0;
    const timer = setInterval(() => {
      if (document.visibilityState === "hidden") return;
      checks += 1;
      if (checks >= CHECKS) {
        clearInterval(timer);
        setStopped(true);
      }
      router.refresh();
    }, CHECK_EVERY_MS);
    return () => clearInterval(timer);
  }, [router]);
  return (
    <p role="status" className="border-b border-[#f2d28d] bg-[#fff8e7] px-5 py-3 text-center text-sm font-semibold leading-6 text-[#765314]">
      {stopped
        ? "PayFast has not confirmed a payment yet. You can close this page. If you paid, we will email you when it is confirmed, so do not pay again."
        : "Checking for your payment. This page updates by itself."}
    </p>
  );
}
