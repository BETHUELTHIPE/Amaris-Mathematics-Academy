import type { ReactNode } from "react";
import { DashboardNavigation, type DashboardSection } from "@/components/site/dashboard-navigation";
import { Footer } from "@/components/site/footer";
import { Header } from "@/components/site/header";
import styles from "./student-dashboard.module.css";

type StudentDashboardShellProps = {
  active: DashboardSection;
  title: string;
  description: string;
  headerAside?: ReactNode;
  children: ReactNode;
};

export function StudentDashboardShell({
  active,
  title,
  description,
  headerAside,
  children,
}: StudentDashboardShellProps) {
  return (
    <main className="min-h-screen min-w-0 bg-[#f5f7fb]">
      <a className={styles.skipLink} href="#student-dashboard-content">Skip to dashboard content</a>
      <Header />
      <section className={styles.banner} aria-labelledby="student-dashboard-title">
        <div className={styles.bannerAccent} data-dashboard-decor aria-hidden="true" />
        <div className="mx-auto flex max-w-7xl min-w-0 flex-col justify-between gap-4 px-4 py-6 sm:px-6 sm:py-9 md:flex-row md:items-center lg:px-8">
          <div className="min-w-0 flex-1">
            <p className="text-xs font-bold uppercase tracking-[.16em] text-[#ffda8b]">Student workspace</p>
            <h1 id="student-dashboard-title" className="mt-2 text-3xl font-semibold leading-tight tracking-[-.04em] [overflow-wrap:anywhere] sm:text-4xl lg:text-5xl">{title}</h1>
            <p className={`${styles.bannerDescription} mt-2 max-w-2xl text-sm leading-6 [overflow-wrap:anywhere] sm:text-base`}>{description}</p>
          </div>
          {headerAside}
        </div>
      </section>
      <section className="mx-auto grid max-w-7xl min-w-0 gap-4 px-4 py-5 sm:px-6 sm:py-8 lg:grid-cols-[minmax(0,228px)_minmax(0,1fr)] lg:gap-7 lg:px-8">
        <DashboardNavigation active={active} />
        <div id="student-dashboard-content" tabIndex={-1} className={styles.content}>{children}</div>
      </section>
      <Footer />
    </main>
  );
}
