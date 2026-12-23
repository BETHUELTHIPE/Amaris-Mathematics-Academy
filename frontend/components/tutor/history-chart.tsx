import { axisTop, ChartFrame } from "@/components/tutor/chart-frame";
import type { TutorHistoryMonth } from "@/lib/tutor-api";

export function TutorHistoryChart({ monthly }: { monthly: TutorHistoryMonth[] }) {
  const data = monthly.map(row => ({ month: row.month, earnings: Number(row.earnings) }));
  const top = axisTop(data.map(row => row.earnings));
  const points = data.map((row, index) => ({ ...row, x: (index + .5) / data.length * 100, y: 100 - Math.max(0, row.earnings) / top * 100 }));
  return <ChartFrame className="h-64" top={top} labels={data.map(row => row.month)} format={value => `R${value.toLocaleString("en-ZA")}`}>
    <svg viewBox="0 0 100 100" preserveAspectRatio="none" className="absolute inset-0 h-full w-full overflow-visible">
      <polyline points={points.map(point => `${point.x},${point.y}`).join(" ")} fill="none" stroke="#1f5bbd" strokeWidth={2} vectorEffect="non-scaling-stroke" />
    </svg>
    {points.map(point => <span key={point.month} title={`${point.month}: R${point.earnings.toLocaleString("en-ZA")}`}
      className="absolute size-2.5 -translate-x-1/2 translate-y-[-50%] rounded-full border-2 border-[#1f5bbd] bg-white" style={{ left: `${point.x}%`, top: `${point.y}%` }} />)}
  </ChartFrame>;
}
