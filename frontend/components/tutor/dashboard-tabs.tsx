"use client";

import { useState, type ReactNode } from "react";

const sections = ["Teaching", "Performance", "Earnings"] as const;
type Section = typeof sections[number];

export function TutorDashboardTabs({ teaching, performance, earnings, initialSection = "Teaching" }: {
  teaching: ReactNode; performance: ReactNode; earnings: ReactNode; initialSection?: Section;
}) {
  const [active, setActive] = useState<Section>(initialSection);
  const panels = { Teaching: teaching, Performance: performance, Earnings: earnings };
  return <div className="min-w-0 space-y-4">
    <nav aria-label="Tutor dashboard sections" className="grid grid-cols-3 gap-1 rounded-2xl border border-[#dce4ef] bg-white p-1 sm:gap-2 sm:p-2">
      {sections.map(section => <button
        key={section}
        type="button"
        aria-pressed={active === section}
        onClick={() => setActive(section)}
        className={`min-h-11 min-w-0 rounded-xl px-1 text-xs font-semibold focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[#1f5bbd] sm:px-4 sm:text-sm ${active === section ? "bg-[#0b2a5b] text-white" : "text-[#263852] hover:bg-[#edf3ff]"}`}
      >{section}</button>)}
    </nav>
    {panels[active]}
  </div>;
}
