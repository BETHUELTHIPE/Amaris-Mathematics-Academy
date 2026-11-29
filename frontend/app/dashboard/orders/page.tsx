import type { Metadata } from "next";
import Link from "next/link";
import { ArrowLeft, CreditCard, Video } from "lucide-react";
import { Header } from "@/components/site/header";
import { Footer } from "@/components/site/footer";
import { requireVerifiedStudent } from "@/lib/auth";
import { getStudentOrders, type StudentOrders } from "@/lib/student-api";

export const dynamic = "force-dynamic";
export const metadata: Metadata = {
  title: "Orders & Payments",
  robots: { index: false, follow: false },
};

const statusStyles: Record<string, string> = {
  paid: "bg-[#daf5ec] text-[#13715f]",
  confirmed: "bg-[#daf5ec] text-[#13715f]",
  completed: "bg-[#daf5ec] text-[#13715f]",
  pending: "bg-[#fff3d6] text-[#7b5710]",
  pending_payment: "bg-[#fff3d6] text-[#7b5710]",
};

function StatusBadge({ status }: { status: string }) {
  const style = statusStyles[status] ?? "bg-[#eef1f6] text-[#46556e]";
  return (
    <span className={`rounded-full px-3 py-1 text-xs font-bold capitalize ${style}`}>
      {status.replaceAll("_", " ")}
    </span>
  );
}

function formatDate(input: string): string {
  return new Intl.DateTimeFormat("en-ZA", {
    dateStyle: "medium",
    timeStyle: "short",
    timeZone: "Africa/Johannesburg",
  }).format(new Date(input));
}

export default async function OrdersPage() {
  await requireVerifiedStudent("/dashboard/orders");

  let orders: StudentOrders | null = null;
  try {
    orders = await getStudentOrders();
  } catch {
    orders = null;
  }

  return (
    <main className="min-h-screen bg-[#f5f7fb]">
      <Header />
      <section className="mx-auto max-w-4xl px-5 py-12 lg:px-8 lg:py-16">
        <Link href="/dashboard" className="inline-flex items-center gap-2 text-sm font-semibold text-[#1f5bbd]">
          <ArrowLeft className="size-4" /> Back to dashboard
        </Link>
        <h1 className="mt-6 text-4xl font-semibold tracking-[-.045em]">Orders &amp; payments</h1>
        <p className="mt-3 text-[#60708a]">
          Status changes only after the academy receives a verified payment notification. If you have just paid, refresh in a minute. Please do not pay twice.
        </p>

        {!orders ? (
          <div className="mt-8 rounded-2xl border border-[#f2d28d] bg-[#fff8e7] p-5 text-sm text-[#765314]">
            Your orders are temporarily unavailable. Your payments are safe; please try again shortly.
          </div>
        ) : (
          <div className="mt-8 grid gap-8">
            <div>
              <h2 className="flex items-center gap-2 text-lg font-semibold"><CreditCard className="size-5 text-[#1f5bbd]" /> Course payments</h2>
              {orders.payments.length === 0 ? (
                <p className="mt-3 rounded-2xl border border-[#dce4ef] bg-white p-5 text-sm text-[#60708a]">No course payments yet.</p>
              ) : (
                <ul className="mt-3 grid gap-3">
                  {orders.payments.map((payment) => (
                    <li key={payment.payment_reference} className="rounded-2xl border border-[#dce4ef] bg-white p-5">
                      <div className="flex flex-wrap items-center justify-between gap-3">
                        <p className="font-semibold">{payment.course_title}</p>
                        <StatusBadge status={payment.status} />
                      </div>
                      <p className="mt-2 text-sm text-[#60708a]">
                        {payment.currency === "ZAR" ? "R" : `${payment.currency} `}{payment.amount} · {formatDate(payment.created_at)}
                      </p>
                      <p className="mt-1 font-mono text-xs text-[#8794a8]">{payment.payment_reference}</p>
                      {payment.status === "pending" && (
                        <Link
                          href={`/payments/pending?reference=${encodeURIComponent(payment.payment_reference)}`}
                          className="mt-3 inline-block text-sm font-semibold text-[#1f5bbd]"
                        >
                          Check payment status
                        </Link>
                      )}
                    </li>
                  ))}
                </ul>
              )}
            </div>

            <div>
              <h2 className="flex items-center gap-2 text-lg font-semibold"><Video className="size-5 text-[#1f5bbd]" /> Zoom live classes</h2>
              {orders.live_class_bookings.length === 0 ? (
                <p className="mt-3 rounded-2xl border border-[#dce4ef] bg-white p-5 text-sm text-[#60708a]">
                  No live class bookings yet. <Link href="/book-online-live-class" className="font-semibold text-[#1f5bbd]">Book a tutor slot</Link>.
                </p>
              ) : (
                <ul className="mt-3 grid gap-3">
                  {orders.live_class_bookings.map((booking) => (
                    <li key={booking.booking_reference} className="rounded-2xl border border-[#dce4ef] bg-white p-5">
                      <div className="flex flex-wrap items-center justify-between gap-3">
                        <p className="font-semibold">{booking.topic}</p>
                        <StatusBadge status={booking.status} />
                      </div>
                      <p className="mt-2 text-sm text-[#60708a]">
                        {booking.tutor} · {formatDate(booking.starts_at)} · R{booking.amount}
                      </p>
                      <p className="mt-1 font-mono text-xs text-[#8794a8]">{booking.booking_reference}</p>
                      <Link
                        href={`/book-online-live-class/confirmation?reference=${encodeURIComponent(booking.booking_reference)}`}
                        className="mt-3 inline-block text-sm font-semibold text-[#1f5bbd]"
                      >
                        {booking.status === "confirmed" ? "View class & Zoom link" : "Check booking status"}
                      </Link>
                    </li>
                  ))}
                </ul>
              )}
            </div>
          </div>
        )}
      </section>
      <Footer />
    </main>
  );
}
