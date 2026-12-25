"use client";

import { useRouter } from "next/navigation";
import { useEffect } from "react";

const CHECK_EVERY_MS = 5_000;
const CHECKS = 24;

/** PayFast confirms a payment a few seconds after the student returns, so look again for two minutes. */
export function PaymentStatusRefresh() {
  const router = useRouter();
  useEffect(() => {
    let checks = 0;
    const timer = setInterval(() => {
      if (document.visibilityState === "hidden") return;
      checks += 1;
      if (checks >= CHECKS) clearInterval(timer);
      router.refresh();
    }, CHECK_EVERY_MS);
    return () => clearInterval(timer);
  }, [router]);
  return null;
}
