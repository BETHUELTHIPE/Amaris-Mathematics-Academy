import Link from "next/link";
import { ArrowUpRight, BriefcaseBusiness, CalendarDays, LibraryBig } from "lucide-react";

const routes = [
  { key: "dashboard", href: "/tutor/dashboard", label: "Tutor dashboard", detail: "Lessons, progress and earnings", Icon: CalendarDays },
  { key: "library", href: "/tutor/dashboard/library", label: "Library", detail: "Share textbooks and worksheets", Icon: LibraryBig },
  { key: "personnel", href: "/tutor/dashboard/personnel", label: "Employment and personnel forms", detail: "Agreements, leave and records", Icon: BriefcaseBusiness },
] as const;

export function TutorWorkspaceSkipLink() {
  return <a href="#tutor-workspace" className="sr-only z-50 rounded-lg bg-white px-4 py-3 font-semibold text-[#0b2a5b] shadow-sm focus:not-sr-only focus:fixed focus:start-4 focus:top-4">
    Skip to tutor workspace
  </a>;
}

export function TutorWorkspaceNav({ current }: { current: typeof routes[number]["key"] }) {
  return (
    <nav aria-label="Tutor workspace" className="grid min-w-0 gap-2 sm:grid-cols-3 sm:gap-3">
      {routes.map(({ key, href, label, detail, Icon }) => {
        const active = key === current;
        return (
          <Link key={key} href={href} prefetch={false} aria-current={active ? "page" : undefined}
            className={`flex min-h-14 min-w-0 items-center gap-3 rounded-2xl border p-3 outline-offset-4 focus-visible:outline focus-visible:outline-2 focus-visible:outline-[#1f5bbd] sm:items-start sm:p-4 ${active ? "border-[#0b2a5b] bg-[#edf3ff]" : "border-[#dce4ef] bg-white hover:border-[#8ca8d1] hover:bg-[#f7faff]"}`}>
            <span aria-hidden="true" className="grid size-9 shrink-0 place-items-center rounded-xl bg-[#0b2a5b] text-white">
              <Icon className="size-4" />
            </span>
            <span className="min-w-0 grow">
              <span className="block text-sm font-bold leading-snug text-[#0b2a5b] [overflow-wrap:anywhere]">{label}</span>
              <span className="mt-1 hidden text-xs leading-5 text-[#465a77] sm:block">{detail}</span>
            </span>
            {!active && <ArrowUpRight aria-hidden="true" className="size-4 shrink-0 text-[#31537e]" />}
          </Link>
        );
      })}
    </nav>
  );
}
