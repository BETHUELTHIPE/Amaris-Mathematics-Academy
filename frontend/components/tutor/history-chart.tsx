import { ChartOnView } from "@/components/tutor/chart-on-view";
import type { TutorHistoryMonth } from "@/lib/tutor-api";

export function TutorHistoryChart({ monthly }: { monthly: TutorHistoryMonth[] }) {
  return <ChartOnView kind="history" monthly={monthly.map(row => ({month: row.month, earnings: row.earnings}))} />;
}
