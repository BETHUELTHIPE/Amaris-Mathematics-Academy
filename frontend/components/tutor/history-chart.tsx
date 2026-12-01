"use client";

import { CartesianGrid, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import type { TutorHistoryMonth } from "@/lib/tutor-api";

export function TutorHistoryChart({ monthly }: { monthly: TutorHistoryMonth[] }) {
  const data = monthly.map(row => ({ month: row.month, earnings: Number(row.earnings) }));
  return <div className="mt-4 h-64 min-w-0 w-full" aria-hidden="true">
    <ResponsiveContainer width="100%" height="100%">
      <LineChart data={data} margin={{ top: 12, right: 12, bottom: 8, left: 8 }}>
        <CartesianGrid strokeDasharray="3 3" />
        <XAxis dataKey="month" tick={{ fontSize: 10 }} minTickGap={24} />
        <YAxis tick={{ fontSize: 11 }} tickFormatter={value => `R${value}`} />
        <Tooltip />
        <Line type="monotone" dataKey="earnings" name="Earnings (ZAR)" stroke="#1f5bbd" strokeWidth={2} isAnimationActive={false} />
      </LineChart>
    </ResponsiveContainer>
  </div>;
}
