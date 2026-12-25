import Link from "next/link";
import {
  Bell,
  BookOpen,
  Calculator,
  CreditCard,
  GitBranch,
  FileText,
  FolderOpen,
  LayoutDashboard,
  LibraryBig,
  MessageSquareText,
  UserRound,
} from "lucide-react";
import styles from "./student-dashboard.module.css";

export type DashboardSection = "overview" | "orders" | "notifications" | "library" | "exam-papers" | "profile" | "math-tutor" | "exam-preparations" | "support";

const items = [
  { key: "overview", label: "Overview", href: "/dashboard", icon: LayoutDashboard },
  { key: "courses", label: "My courses", href: "/dashboard#my-courses", icon: BookOpen },
  { key: "math-tutor", label: "AI Mathematics Tutor", href: "/dashboard/ai-math-tutor", icon: Calculator },
  { key: "exam-preparations", label: "My Exam Preparations", href: "/dashboard/exam-preparations", icon: FolderOpen },
  { key: "library", label: "Library", href: "/dashboard/library", icon: LibraryBig },
  { key: "exam-papers", label: "Past papers & memos", href: "/dashboard/exam-papers", icon: FileText },
  { key: "workflows", label: "My workflows", href: "/dashboard#my-workflows", icon: GitBranch },
  { key: "orders", label: "Orders & payments", href: "/dashboard/orders", icon: CreditCard },
  { key: "notifications", label: "Notifications", href: "/dashboard/notifications", icon: Bell },
  { key: "support", label: "Complaint or Suggestion Box", href: "/dashboard/complaint-or-suggestion", icon: MessageSquareText },
  { key: "profile", label: "Profile & security", href: "/dashboard/account", icon: UserRound },
] as const;

export function DashboardNavigation({ active }: { active: DashboardSection }) {
  return (
    <aside className="h-fit min-w-0 rounded-2xl border border-[#dce4ef] bg-white p-2.5 lg:sticky lg:top-6 lg:max-h-[calc(100dvh-3rem)] lg:overflow-y-auto lg:p-3">
      <p className="mb-1 px-2 text-sm font-bold text-[#475b76]">Workspace links</p>
      <nav className="grid grid-cols-2 gap-1 sm:grid-cols-4 lg:grid-cols-1" aria-label="Dashboard navigation">
        {items.map(({ key, label, href, icon: Icon }) => {
          const isActive = key === active;
          return (
            <Link
              key={key}
              href={href}
              prefetch={false}
              aria-current={isActive ? "page" : undefined}
              className={`${styles.navLink} flex min-h-11 min-w-0 items-center gap-2 rounded-lg border px-2 py-2 text-[.8125rem] font-semibold leading-4 lg:gap-3 lg:px-3 lg:text-sm ${isActive ? "border-[#b7d0f0] bg-[#edf4ff] text-[#0b2a5b]" : "border-transparent text-[#365276] hover:bg-[#f1f5fa] focus-visible:bg-[#f1f5fa]"}`}
            >
              <Icon aria-hidden="true" className="size-4 shrink-0" />
              <span className="min-w-0 [overflow-wrap:anywhere]">{label}</span>
            </Link>
          );
        })}
      </nav>
    </aside>
  );
}
