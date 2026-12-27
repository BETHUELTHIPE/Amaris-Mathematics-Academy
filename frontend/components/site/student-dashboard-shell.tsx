import { Suspense, type ReactNode } from "react";
import Image from "next/image";
import Link from "next/link";
import { signOutAction } from "@/app/auth/actions";
import { academyBrand } from "@/lib/brand";
import { getManagedBrand } from "@/lib/cms";
import { isSchoolTeacher } from "@/lib/student-api";
import { DashboardNavigation, type DashboardSection } from "@/components/site/dashboard-navigation";
import { CurveBackdrop } from "@/components/site/hero-curve";
import styles from "./student-dashboard.module.css";

function WorkspaceLogo({ src }: { src: string }) {
  return <Image src={src} alt="" width={48} height={48} loading="eager" unoptimized
    className="size-11 shrink-0 rounded-xl bg-white object-contain p-1 sm:size-12" />;
}

async function ManagedWorkspaceLogo() {
  const brand = await getManagedBrand();
  return <WorkspaceLogo src={brand.logoPath} />;
}

async function WorkspaceName() {
  return await isSchoolTeacher() ? "Teacher workspace" : "Student workspace";
}

function WorkspaceHeader() {
  return <header className="border-b border-[#1d3861] bg-[#071a38] text-white">
    <div className="mx-auto flex min-h-16 max-w-7xl min-w-0 items-center justify-between gap-2 px-4 py-2 sm:px-6 lg:px-8">
      <Link href="/" prefetch={false} aria-label="Amaris Mathematics Academy home"
        className="inline-flex min-h-11 min-w-0 items-center gap-2 rounded-lg font-bold leading-tight focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[#ffda8b] sm:gap-3">
        <Suspense fallback={<WorkspaceLogo src={academyBrand.logoPath} />}>
          <ManagedWorkspaceLogo />
        </Suspense>
        <span>Amaris<span className="hidden font-normal text-[#d9e7fc] sm:inline"> Mathematics Academy</span></span>
      </Link>
      <form action={signOutAction}>
        <button type="submit" className="min-h-11 whitespace-nowrap rounded-lg border border-[#6b83a6] px-3 text-sm font-semibold text-white hover:bg-[#16315b] focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[#ffda8b]">Sign out</button>
      </form>
    </div>
  </header>;
}

function WorkspaceFooter() {
  return <footer className="border-t border-[#dce4ef] bg-white text-sm text-[#455775]">
    <div className="mx-auto flex max-w-7xl flex-wrap items-center justify-between gap-x-6 px-4 py-4 sm:px-6 lg:px-8">
      <span>Amaris Mathematics Academy</span>
      <nav aria-label="Student support" className="flex flex-wrap gap-x-5 font-semibold text-[#1f5bbd]">
        <Link href="/contact" prefetch={false} className="inline-flex min-h-11 items-center hover:underline">Get help</Link>
        <Link href="/terms" prefetch={false} className="inline-flex min-h-11 items-center hover:underline">Student terms</Link>
        <Link href="/privacy" prefetch={false} className="inline-flex min-h-11 items-center hover:underline">Privacy</Link>
      </nav>
    </div>
  </footer>;
}

type StudentDashboardShellProps = {
  active: DashboardSection;
  title: string;
  description: string;
  headerDetails?: ReactNode;
  headerAside?: ReactNode;
  children: ReactNode;
};

export function StudentDashboardShell({
  active,
  title,
  description,
  headerDetails,
  headerAside,
  children,
}: StudentDashboardShellProps) {
  return (
    <main className="min-h-screen min-w-0 bg-[#f5f7fb]">
      <script src="/student-presence.js" async />
      <a className={styles.skipLink} href="#student-dashboard-content">Skip to dashboard content</a>
      <WorkspaceHeader />
      <section className={styles.banner} aria-labelledby="student-dashboard-title">
        <div className={`${styles.bannerAccent} [mask-image:linear-gradient(to_right,transparent_45%,#000_80%)]`} data-dashboard-decor aria-hidden="true"><CurveBackdrop only="wide" /></div>
        <div className="mx-auto flex max-w-7xl min-w-0 flex-col justify-between gap-4 px-4 py-6 sm:px-6 sm:py-9 md:flex-row md:items-center lg:px-8">
          <div className="min-w-0 flex-1">
            <p className="text-sm font-bold text-[#ffda8b]"><Suspense fallback={"\u00a0"}><WorkspaceName /></Suspense></p>
            <h1 id="student-dashboard-title" className="mt-2 text-3xl font-semibold leading-tight tracking-[-.04em] [overflow-wrap:anywhere] sm:text-4xl lg:text-5xl">{title}</h1>
            <p className={`${styles.bannerDescription} mt-2 max-w-2xl text-sm leading-6 [overflow-wrap:anywhere] sm:text-base`}>{description}</p>
            {headerDetails}
          </div>
          {headerAside}
        </div>
      </section>
      <section className="mx-auto grid max-w-7xl min-w-0 gap-4 px-4 py-5 sm:px-6 sm:py-8 lg:grid-cols-[minmax(0,228px)_minmax(0,1fr)] lg:gap-7 lg:px-8">
        <DashboardNavigation active={active} />
        <div id="student-dashboard-content" tabIndex={-1} className={styles.content}>{children}</div>
      </section>
      <WorkspaceFooter />
    </main>
  );
}
