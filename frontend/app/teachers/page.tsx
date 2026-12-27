import type { Metadata } from "next";
import Link from "next/link";
import { Calculator, CalendarDays, Video } from "lucide-react";
import { Footer } from "@/components/site/footer";
import { Header } from "@/components/site/header";
import { PageHero } from "@/components/site/hero-curve";

export const metadata: Metadata = {
  title: "Online training for school teachers",
  description: "Mathematics training for South African teachers, all year round: request videos, book live sessions with a tutor and work with an AI Tutor. CAPS and IEB Grades 8 to 12, NC(V) Levels 2 to 4 and university.",
};

const ways = [
  { icon: Video, title: "Request a video", text: "Send us a topic, an exam question or a worksheet. A tutor records the full explanation, and you watch it on your dashboard as often as you like.", detail: "You see the price before you pay." },
  { icon: CalendarDays, title: "Book a live session", text: "Choose a tutor, a day and a time, Monday to Sunday, day or night. The tutor accepts, you pay, and you meet on Zoom.", detail: "R250 per hour." },
  { icon: Calculator, title: "Work with the AI Tutor", text: "Ask about a problem and go through it one step at a time. It is on your dashboard for Grades 8 to 12 and NC(V) Levels 2 to 4.", detail: "It opens after your first payment." },
];
const programmes = [
  ["CAPS", "Grades 8, 9, 10, 11 and 12"],
  ["IEB", "Grades 8, 9, 10, 11 and 12"],
  ["NC(V)", "Levels 2, 3 and 4"],
  ["University", "First year to honours"],
];
const steps = [
  "Register with your school, the grades you teach and your subjects.",
  "Verify your email address. Your dashboard opens and we email you your teacher number.",
  "Your classes are waiting on your dashboard. Tap one, and the AI Tutor, library and past papers follow.",
];

export default function TeachersPage() {
  return <main className="min-h-screen bg-[#f5f7fb]"><Header />
    <PageHero curve="sine" title="Full-time online training for mathematics teachers">
      <p>Train all year round, at times that fit your school day. Request a video, book a live session with a tutor, or work with the AI Tutor.</p>
      <div className="mt-8 flex flex-wrap gap-3 text-base">
        <Link href="/teachers/register" className="inline-flex min-h-12 items-center rounded-full bg-[#ffcc66] px-6 font-bold text-[#07152d] hover:bg-[#ffda8b]">Register as a teacher</Link>
        <Link href="/login" className="inline-flex min-h-12 items-center rounded-full border border-white/50 px-6 font-bold text-white hover:bg-white/10">Teacher sign in</Link>
      </div>
    </PageHero>
    <section aria-labelledby="ways-to-train" className="mx-auto max-w-7xl px-5 py-14 lg:px-8 lg:py-20">
      <h2 id="ways-to-train" className="text-3xl font-semibold tracking-tight text-[#0b2347]">Three ways to train</h2>
      <div className="mt-8 grid gap-10 md:grid-cols-3">
        {ways.map(({ icon: Icon, title, text, detail }) => <div key={title}>
          <Icon aria-hidden="true" className="size-8 text-[#1f5bbd]" />
          <h3 className="mt-4 text-xl font-semibold text-[#0b2347]">{title}</h3>
          <p className="mt-2 leading-7 text-[#455775]">{text}</p>
          <p className="mt-2 font-semibold text-[#0b2347]">{detail}</p>
        </div>)}
      </div>
    </section>
    <section aria-labelledby="what-you-teach" className="border-y border-[#dce4ef] bg-white"><div className="mx-auto grid max-w-7xl gap-8 px-5 py-14 lg:grid-cols-[1fr_1.4fr] lg:px-8 lg:py-20">
      <div>
        <h2 id="what-you-teach" className="text-3xl font-semibold tracking-tight text-[#0b2347]">Every class you teach</h2>
        <p className="mt-4 leading-7 text-[#455775]">One account covers all of these. Mathematical Literacy is included from Grade 10.</p>
      </div>
      <dl className="divide-y divide-[#dce4ef]">
        {programmes.map(([name, levels]) => <div key={name} className="grid gap-1 py-4 first:pt-0 sm:grid-cols-[10rem_1fr]"><dt className="text-lg font-semibold text-[#0b2347]">{name}</dt><dd className="text-lg text-[#455775]">{levels}</dd></div>)}
      </dl>
    </div></section>
    <section aria-labelledby="how-to-start" className="mx-auto max-w-7xl px-5 py-14 lg:px-8 lg:py-20">
      <h2 id="how-to-start" className="text-3xl font-semibold tracking-tight text-[#0b2347]">How to start</h2>
      <ol className="mt-6 grid gap-6 md:grid-cols-3">{steps.map((step, index) => <li key={step} className="flex gap-4 leading-7 text-[#263852]"><span className="grid size-9 shrink-0 place-items-center rounded-full bg-[#0b2a5b] font-bold text-white">{index + 1}</span>{step}</li>)}</ol>
      <p className="mt-10 text-lg leading-8 text-[#455775]">Are you studying at a university, or training to be a teacher? <Link href="/register" className="font-semibold text-[#1f5bbd] underline underline-offset-4">Register as a university student</Link> to request videos and book live sessions in the same way.</p>
    </section>
    <Footer /></main>;
}
