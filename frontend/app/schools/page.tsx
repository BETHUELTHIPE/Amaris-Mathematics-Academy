import type { Metadata } from "next";
import Link from "next/link";
import { ChartNoAxesColumn, ShieldCheck, Users } from "lucide-react";
import { Footer } from "@/components/site/footer";
import { Header } from "@/components/site/header";

export const metadata: Metadata = {
  title: "Amaris for schools",
  description: "Accounts for South African schools and TVET colleges to follow their learners’ progress in mathematics, Grades 8 to 12 and NC(V) Levels 2 to 4.",
};

const parts = [
  { icon: Users, title: "Add learners and teachers", text: "Upload an Excel sheet with all your learners and we email each one how to sign in, or send one link to your class groups. Give each teacher the grades they teach." },
  { icon: ChartNoAxesColumn, title: "See how they are doing", text: "Attendance, homework, marks and course progress for each learner, with a list you can download for Excel." },
  { icon: ShieldCheck, title: "Learners stay in control", text: "You see a learner only after they agree, and they can stop at any time. Payments and messages are never shown." },
];
const steps = ["Create your sign-in and choose your school from the official list.", "We telephone the school to check, then email you that the account is open.", "Upload your learners or share your school’s link, and add your teachers."];

export default function SchoolsPage() {
  return <main className="min-h-screen bg-[#f5f7fb]"><Header />
    <section className="bg-[#0b2347] text-white"><div className="mx-auto max-w-7xl px-5 py-16 lg:px-8 lg:py-24">
      <h1 className="max-w-3xl text-4xl font-semibold tracking-tight sm:text-5xl">Follow your learners’ progress in mathematics</h1>
      <p className="mt-5 max-w-2xl text-lg leading-8 text-white/85">For every South African school and TVET college: Grades 8 to 12, CAPS and IEB, and NC(V) Levels 2 to 4.</p>
      <div className="mt-8 flex flex-wrap gap-3">
        <Link href="/schools/register" className="inline-flex min-h-12 items-center rounded-full bg-[#ffcc66] px-6 font-bold text-[#07152d] hover:bg-[#ffda8b]">Open a school account</Link>
        <Link href="/login?next=/school" className="inline-flex min-h-12 items-center rounded-full border border-white/50 px-6 font-bold hover:bg-white/10">School sign in</Link>
      </div>
    </div></section>
    <section aria-label="What a school account does" className="mx-auto grid max-w-7xl gap-8 px-5 py-14 md:grid-cols-3 lg:px-8">
      {parts.map(({ icon: Icon, title, text }) => <div key={title}><Icon aria-hidden="true" className="size-8 text-[#1f5bbd]" /><h2 className="mt-4 text-xl font-semibold text-[#0b2347]">{title}</h2><p className="mt-2 leading-7 text-[#455775]">{text}</p></div>)}
    </section>
    <section className="border-t border-[#dce4ef] bg-white"><div className="mx-auto max-w-7xl px-5 py-14 lg:px-8">
      <h2 className="text-3xl font-semibold tracking-tight text-[#0b2347]">How to start</h2>
      <ol className="mt-6 grid gap-6 md:grid-cols-3">{steps.map((step, index) => <li key={step} className="flex gap-4 leading-7 text-[#263852]"><span className="grid size-9 shrink-0 place-items-center rounded-full bg-[#0b2a5b] font-bold text-white">{index + 1}</span>{step}</li>)}</ol>
    </div></section>
    <Footer /></main>;
}
