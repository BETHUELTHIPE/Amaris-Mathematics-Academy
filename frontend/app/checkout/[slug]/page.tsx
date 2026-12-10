import Link from "next/link";
import { notFound } from "next/navigation";
import { ArrowLeft, ShieldCheck } from "lucide-react";
import { Header } from "@/components/site/header";
import { Footer } from "@/components/site/footer";
import { requireVerifiedStudent } from "@/lib/auth";
import { getManagedCourse } from "@/lib/cms";
import { formatRand } from "@/lib/courses";

export const dynamic = "force-dynamic";
export const metadata = { title: "Review Course Purchase", robots: { index: false, follow: false } };

export default async function CheckoutPage({ params, searchParams }: {
  params: Promise<{ slug: string }>;
  searchParams: Promise<{ checkout?: string }>;
}) {
  const { slug } = await params;
  if (!/^[A-Za-z0-9_-]{1,200}$/.test(slug)) notFound();
  const review = `/checkout/${encodeURIComponent(slug)}`;
  await requireVerifiedStudent(review);
  const course = await getManagedCourse(slug);
  if (!course) notFound();
  const { checkout } = await searchParams;

  return <main className="min-h-screen min-w-0 bg-[#f5f7fb]"><Header />
    <section className="mx-auto max-w-2xl min-w-0 px-4 py-8 sm:px-5 sm:py-16 lg:py-24">
      <Link href={`/courses/${encodeURIComponent(slug)}`} className="inline-flex min-h-11 items-center gap-2 rounded-lg text-sm font-semibold text-[#1f5bbd] hover:underline"><ArrowLeft className="size-4" />Back to course</Link>
      <div className="mt-5 min-w-0 rounded-[2rem] border border-[#dce4ef] bg-white p-5 shadow-[0_25px_75px_rgba(7,21,45,.1)] sm:p-10">
        <p className="eyebrow">Review your course purchase</p>
        <h1 className="mt-4 break-words text-3xl font-semibold sm:text-4xl">{course.title}</h1>
        <p className="mt-4 text-xl font-bold text-[#263852]">{formatRand(course.price)}</p>
        <p className="mt-3 text-sm leading-6 text-[#455775]">One upfront payment for access to this course. Access opens only after PayFast verifies the payment.</p>
        {(checkout === "unavailable" || checkout === "closed") && <p role="alert" className="mt-4 text-sm text-[#98282b]">
          {checkout === "closed" ? "This payment attempt is closed. You can start a new attempt from this page." : "Checkout could not be prepared. Check your orders before trying again."}
        </p>}
        <form action={`${review}/prepare`} method="post" className="mt-6">
          <input type="hidden" name="attempt" value={crypto.randomUUID()} />
          <button type="submit" className="flex min-h-12 w-full items-center justify-center gap-2 rounded-full bg-[#0b2a5b] px-5 py-3 font-bold text-white hover:bg-[#123d79]">
            <ShieldCheck className="size-4" aria-hidden="true" /> Prepare secure checkout
          </button>
        </form>
        <Link href="/dashboard/orders" className="mt-5 inline-flex min-h-11 items-center text-sm font-semibold text-[#1f5bbd]">View existing orders</Link>
      </div>
    </section><Footer /></main>;
}
