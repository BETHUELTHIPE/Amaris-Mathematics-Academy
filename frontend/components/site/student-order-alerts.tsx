import Link from "next/link";
import { AlertCircle } from "lucide-react";
import type { StudentOrder } from "@/lib/student-api";

const SHOWN = 3;
const COURSE_REMINDER_MS = 24 * 60 * 60 * 1000;

type OrderAlert = { order: StudentOrder; title: string; message: string; action: string; href: string };

/** What the student must do or know about an order that is not finished, or null. */
function orderAlert(order: StudentOrder, orders: StudentOrder[], now: number): OrderAlert | null {
  if (order.status === "payment_review") {
    return {
      order,
      title: "We are checking your payment",
      message: "PayFast received your money, but the order could not be completed automatically. Our team will contact you. Please do not pay again.",
      action: "View order",
      href: order.href,
    };
  }
  if (order.kind !== "course" && order.status === "pending_payment") {
    return {
      order,
      title: "Waiting for payment",
      message: order.kind === "live_class" ? "Your class is confirmed only after you pay." : "Your video joins the queue only after you pay.",
      action: "Continue",
      href: order.href,
    };
  }
  if (order.kind !== "course") return null;
  const paid = orders.some((other) => other.kind === "course" && other.href === order.href && other.paid_at);
  const recent = now - new Date(order.created_at).getTime() < COURSE_REMINDER_MS;
  if (paid || !recent || !["pending", "failed"].includes(order.status)) return null;
  return {
    order,
    title: order.status === "failed" ? "Your payment did not go through" : "Waiting for payment",
    message: order.status === "failed" ? "Your course is not open yet. You can try to pay again." : "Your course opens after PayFast confirms your payment.",
    action: order.status === "failed" ? "Try again" : "Check payment",
    href: order.status === "failed" ? order.href.replace("/courses/", "/checkout/") : `/payments/pending?reference=${encodeURIComponent(order.reference)}`,
  };
}

function currentAlerts(orders: StudentOrder[]): OrderAlert[] {
  const now = Date.now();
  return orders.map((order) => orderAlert(order, orders, now)).filter((alert) => alert !== null);
}

/** Unfinished orders, at the top of the dashboard until they are paid or closed. */
export function StudentOrderAlerts({ orders }: { orders: StudentOrder[] }) {
  const alerts = currentAlerts(orders);
  if (alerts.length === 0) return null;
  return (
    <section aria-labelledby="order-alerts-title" className="mt-4 min-w-0 rounded-2xl border border-[#f2d28d] bg-[#fff8e7] p-4 text-[#765314] sm:p-5">
      <h2 id="order-alerts-title" className="flex items-center gap-2 text-lg font-semibold"><AlertCircle aria-hidden="true" className="size-5 shrink-0" />Your orders need attention</h2>
      <ul className="mt-3 grid gap-3">
        {alerts.slice(0, SHOWN).map(({ order, title, message, action, href }) => (
          <li key={order.reference} className="grid min-w-0 gap-3 rounded-xl border border-[#f2d28d] bg-white p-4 text-sm leading-6 [overflow-wrap:anywhere] md:grid-cols-[minmax(0,1fr)_auto] md:items-center">
            <div className="min-w-0">
              <h3 className="font-semibold text-[#0b2347]">{title}: {order.title}</h3>
              <p className="mt-1 text-[#465e7d]">{message}</p>
            </div>
            <Link href={href} prefetch={false} aria-label={`${action}: ${order.title}`} className="inline-flex min-h-11 items-center justify-center rounded-xl bg-[#0d2f61] px-5 font-bold text-white hover:bg-[#1b477f]">{action}</Link>
          </li>
        ))}
      </ul>
      {alerts.length > SHOWN && <Link href="/dashboard/orders" className="mt-3 inline-flex min-h-11 items-center font-bold text-[#17488b] underline">See all orders</Link>}
    </section>
  );
}
