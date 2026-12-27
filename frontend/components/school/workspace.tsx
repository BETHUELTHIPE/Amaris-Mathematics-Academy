import type { ReactNode } from "react";
import Image from "next/image";
import Link from "next/link";
import { signOutAction } from "@/app/auth/actions";
import { academyBrand } from "@/lib/brand";
import type { OpenSchool } from "@/lib/school-api";

type Section = "learners" | "tutors" | "people";

/** The pages of a school account. Without a school, it is the page that asks for one. */
export function SchoolWorkspace({ school, active, title, description, saved, error, children }: {
  school?: OpenSchool; active?: Section; title: string; description?: string; saved?: string; error?: string; children: ReactNode;
}) {
  const links: { key: Section; label: string; href: string }[] = [
    { key: "learners", label: "Learners", href: "/school" },
    { key: "tutors", label: "Tutors", href: "/school/tutors" },
    ...(school?.role === "manager" ? [{ key: "people" as const, label: "Teachers", href: "/school/people" }] : []),
  ];
  return <main className="flex min-h-screen min-w-0 flex-col bg-[#f5f7fb] text-[#0b2347]">
    <a href="#school-workspace" className="sr-only focus:not-sr-only focus:absolute focus:z-10 focus:rounded focus:bg-white focus:p-3">Skip to the page content</a>
    <header className="bg-[#07152d] text-white">
      <div className="mx-auto flex max-w-7xl items-center justify-between gap-3 px-4 py-3 sm:px-6 lg:px-8">
        <Link href="/school" prefetch={false} className="inline-flex min-h-11 min-w-0 items-center gap-3 font-bold [overflow-wrap:anywhere]">
          <Image src={academyBrand.logoPath} alt="" width={40} height={40} unoptimized className="size-10 shrink-0 rounded-lg bg-white object-contain p-1" />
          Amaris for schools
        </Link>
        <form action={signOutAction}>
          <button className="min-h-11 whitespace-nowrap rounded-lg border border-white/40 px-3 text-sm font-semibold hover:bg-white/10">Sign out</button>
        </form>
      </div>
    </header>
    <div className="bg-[#0b2a5b] text-white">
      <div className="mx-auto max-w-7xl px-4 pt-6 sm:px-6 sm:pt-8 lg:px-8">
        {school && <p className="text-sm font-bold text-[#ffda8b]">{school.school}, {school.place}</p>}
        <h1 className="mt-2 text-3xl font-semibold tracking-tight [overflow-wrap:anywhere] sm:text-4xl">{title}</h1>
        {description && <p className="mt-2 max-w-2xl leading-7 text-white/85">{description}</p>}
        {school && links.length > 1 ? <nav aria-label="School account" className="mt-5 flex gap-1">
          {links.map(({ key, label, href }) => <Link key={key} href={href} prefetch={false} aria-current={key === active ? "page" : undefined}
            className={`inline-flex min-h-11 items-center rounded-t-xl px-4 font-semibold ${key === active ? "bg-[#f5f7fb] text-[#0b2347]" : "text-white hover:bg-white/10"}`}>{label}</Link>)}
        </nav> : <div className="pb-6 sm:pb-8" />}
      </div>
    </div>
    <div id="school-workspace" tabIndex={-1} className="mx-auto grid w-full max-w-7xl min-w-0 flex-1 content-start gap-4 px-4 py-5 sm:px-6 sm:py-7 lg:px-8">
      {saved && <p role="status" className="rounded-2xl border border-[#9fddce] bg-[#effbf7] p-4 font-semibold text-[#126854]">{saved}</p>}
      {error && <p role="alert" className="rounded-2xl border border-red-200 bg-red-50 p-4 text-red-900">{error}</p>}
      {children}
    </div>
    <footer className="border-t border-[#dce4ef] bg-white">
      <div className="mx-auto flex max-w-7xl flex-wrap justify-between gap-x-6 px-4 py-3 text-sm text-[#455775] sm:px-6 lg:px-8">
        <span className="py-3">Amaris Mathematics Academy</span>
        <span className="flex gap-5 font-semibold text-[#1f5bbd]">
          <Link href="/contact" prefetch={false} className="inline-flex min-h-11 items-center hover:underline">Get help</Link>
          <Link href="/privacy" prefetch={false} className="inline-flex min-h-11 items-center hover:underline">Privacy</Link>
        </span>
      </div>
    </footer>
  </main>;
}
