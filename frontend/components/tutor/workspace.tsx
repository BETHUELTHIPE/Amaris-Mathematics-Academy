import type { ReactNode } from "react";
import Image from "next/image";
import Link from "next/link";
import { signOutAction } from "@/app/auth/actions";
import { academyBrand } from "@/lib/brand";

export function TutorWorkspace({ children }: { children: ReactNode }) {
  return <main className="flex min-h-screen min-w-0 flex-col bg-[#f5f7fb]">
    <a href="#tutor-workspace" className="sr-only focus:not-sr-only focus:absolute focus:z-10 focus:rounded focus:bg-white focus:p-3">Skip to tutor workspace</a>
    <header className="bg-[#07152d] text-white">
      <div className="mx-auto flex max-w-7xl items-center justify-between gap-3 px-5 py-3 lg:px-8">
        <Link href="/tutor/dashboard" prefetch={false} className="inline-flex min-h-11 min-w-0 items-center gap-3 font-bold [overflow-wrap:anywhere]">
          <Image src={academyBrand.logoPath} alt="" width={40} height={40} unoptimized className="size-10 shrink-0 rounded bg-white object-contain p-1" />
          Amaris tutor workspace
        </Link>
        <form action={signOutAction}>
          <button className="min-h-11 whitespace-nowrap rounded-lg border border-white/40 px-3 text-sm font-semibold hover:bg-white/10">Sign out</button>
        </form>
      </div>
    </header>
    <div id="tutor-workspace" tabIndex={-1} className="min-w-0 flex-1">{children}</div>
    <footer className="border-t border-[#dce4ef] bg-white">
      <div className="mx-auto flex max-w-7xl flex-wrap justify-between gap-2 px-5 py-3 text-sm text-[#455775] lg:px-8">
        <span className="py-3">Amaris Mathematics Academy</span>
        <Link href="/contact" prefetch={false} className="inline-flex min-h-11 items-center font-semibold text-[#1f5bbd] hover:underline">Get help</Link>
      </div>
    </footer>
  </main>;
}

export function TutorLoading({ label }: { label: string }) {
  return <div role="status" className="mx-auto my-5 max-w-6xl rounded-2xl border border-[#dce4ef] bg-white p-6 text-sm text-[#455775]">{label}</div>;
}
