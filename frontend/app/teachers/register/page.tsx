import type { Metadata } from "next";
import Link from "next/link";
import { redirect } from "next/navigation";
import { Check } from "lucide-react";
import { Footer } from "@/components/site/footer";
import { Header } from "@/components/site/header";
import { RegistrationForm } from "@/components/site/registration-form";
import { getStudentIdentity } from "@/lib/auth";
import type { LocationValues } from "@/lib/location-data";
import { initialLocation } from "@/lib/location-server";

export const dynamic = "force-dynamic";
export const metadata: Metadata = { title: "Register for teacher training" };

const points = [
  "Request videos on the topics you teach",
  "Book live sessions with a tutor, any day and any time",
  "Work with the AI Tutor from your own dashboard",
  "Change the grade or level whenever you need to",
];

export default async function TeacherRegisterPage({ searchParams }: { searchParams: Promise<{ error?: string } & Partial<LocationValues>> }) {
  const person = await getStudentIdentity();
  // A signed-in person, such as a teacher on a school account, keeps that sign-in and gives only what is missing.
  if (person?.emailVerified) redirect(person.missingDetails.length ? "/account/complete-profile?as=teacher&next=/dashboard" : "/dashboard");
  const params = await searchParams;
  const location = await initialLocation(params);

  return <main className="min-h-screen bg-[#f5f7fb]">
    <Header />
    <section className="mx-auto grid max-w-7xl gap-10 px-5 py-12 lg:grid-cols-[.8fr_1.2fr] lg:items-start lg:px-8 lg:py-20">
      <div className="lg:sticky lg:top-36">
        <h1 className="section-title">Create your teacher account</h1>
        <p className="mt-6 max-w-xl text-lg leading-8 text-[#52617a]">For teachers at schools and TVET colleges, and university lecturers. After you verify your email address, your dashboard opens and we email you your teacher number.</p>
        <ul className="mt-8 grid gap-3">
          {points.map(point => <li key={point} className="flex items-center gap-3 font-medium text-[#3f4f67]"><Check aria-hidden="true" className="size-5 shrink-0 text-[#16836d]" />{point}</li>)}
        </ul>
        <p className="mt-8 text-[#52617a]">Are you a student? <Link href="/register" className="font-bold text-[#1f5bbd]">Register as a student</Link></p>
      </div>
      <div className="rounded-[2rem] border border-[#dce4ef] bg-white p-6 shadow-[0_25px_75px_rgba(7,21,45,.1)] sm:p-9">
        <h2 className="text-2xl font-semibold tracking-[-.03em]">Your details</h2>
        <p className="mt-1 text-sm text-[#60708a]">All fields below are required.</p>
        <RegistrationForm teacher error={params.error} location={location} />
        <p className="mt-6 text-center text-sm text-[#60708a]">Already registered? <Link href="/login" className="font-bold text-[#1f5bbd]">Log in</Link></p>
      </div>
    </section>
    <Footer />
  </main>;
}
