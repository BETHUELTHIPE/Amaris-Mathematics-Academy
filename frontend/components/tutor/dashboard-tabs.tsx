import Link from "next/link";

const sections = [["teaching", "Teaching"], ["performance", "Performance"], ["earnings", "Earnings"]] as const;
export type TutorSection = typeof sections[number][0];

export function tutorSection(section?: string, paymentsPage?: string): TutorSection {
  if (section === "teaching" || section === "performance" || section === "earnings") return section;
  return paymentsPage !== undefined ? "earnings" : "teaching";
}

export function TutorDashboardTabs({ active }: { active: TutorSection }) {
  return <nav aria-label="Tutor dashboard sections" className="grid grid-cols-3 gap-1 rounded-2xl border border-[#dce4ef] bg-white p-1 sm:gap-2 sm:p-2">
    {sections.map(([section, title]) => <Link
      key={section}
      href={`/tutor/dashboard?section=${section}#dashboard-section`}
      prefetch={false}
      aria-current={active === section ? "page" : undefined}
      className={`flex min-h-11 min-w-0 items-center justify-center rounded-xl px-1 text-center text-xs font-semibold focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[#1f5bbd] sm:px-4 sm:text-sm ${active === section ? "bg-[#0b2a5b] text-white" : "text-[#263852] hover:bg-[#edf3ff]"}`}
    >{title}</Link>)}
  </nav>;
}
