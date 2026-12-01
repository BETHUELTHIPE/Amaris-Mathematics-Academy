/** Pure display helpers for the tutor analytics dashboard (no imports so they are unit-testable). */

export const WEEK_OPTIONS = [4, 8, 12, 26, 52] as const;
export const DEFAULT_WEEKS = 12;

export function parseWeeks(value: string | string[] | undefined): number {
  const raw = Array.isArray(value) ? value[0] : value;
  const parsed = Number(raw);
  return (WEEK_OPTIONS as readonly number[]).includes(parsed) ? parsed : DEFAULT_WEEKS;
}

export function formatHours(value: number): string {
  return `${Number(value.toFixed(1))} h`;
}

export function formatPercent(value: number | null): string {
  return value === null ? "\u2014" : `${Number(value.toFixed(1))}%`;
}

const dayFormatter = new Intl.DateTimeFormat("en-ZA", { day: "numeric", month: "short", timeZone: "UTC" });
const monthFormatter = new Intl.DateTimeFormat("en-ZA", { month: "short", timeZone: "UTC" });

/** "2026-11-30" -> "30 Nov" (date-only values are calendar days, never shifted by a time zone). */
export function dayLabel(iso: string): string {
  return dayFormatter.format(new Date(`${iso}T00:00:00Z`));
}

/** "2026-11" -> "Nov". */
export function monthLabel(month: string): string {
  return monthFormatter.format(new Date(`${month}-01T00:00:00Z`));
}

export type WeekCounts = { completed: number; awaiting: number; cancelled: number };

export function deliveredCount(week: WeekCounts): number {
  return week.completed + week.awaiting;
}

/** Share of paid sessions that were delivered rather than cancelled; null when there were none. */
export function deliveryRate(week: WeekCounts): number | null {
  const delivered = deliveredCount(week);
  const total = delivered + week.cancelled;
  return total === 0 ? null : Math.round((delivered * 1000) / total) / 10;
}

export function hasActivity(data: { overview: { sessions_delivered: number; sessions_upcoming: number; sessions_cancelled: number } }): boolean {
  const { sessions_delivered, sessions_upcoming, sessions_cancelled } = data.overview;
  return sessions_delivered + sessions_upcoming + sessions_cancelled > 0;
}
