"use client";

import { Bar, BarChart, CartesianGrid, Line, LineChart, ReferenceLine, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";

export function TeachingChartVisual({ rows, target }: { rows: { label: string; value: number }[]; target?: number }) {
  return <ResponsiveContainer width="100%" height="100%">
    <BarChart accessibilityLayer={false} data={rows} margin={{ top: 8, right: 12, bottom: 12, left: 0 }}>
      <CartesianGrid vertical={false} strokeDasharray="3 3" />
      <XAxis dataKey="label" tick={{ fontSize: 10 }} minTickGap={20} />
      <YAxis tick={{ fontSize: 11 }} domain={[0, target ? Math.max(target, ...rows.map(row => row.value)) : "auto"]} />
      <Tooltip />
      {target !== undefined && <ReferenceLine y={target} stroke="#a16207" strokeDasharray="5 4" />}
      <Bar dataKey="value" name="Total" fill="#1f5bbd" radius={[5, 5, 0, 0]} isAnimationActive={false} />
    </BarChart>
  </ResponsiveContainer>;
}

export function HistoryChartVisual({ monthly }: { monthly: { month: string; earnings: string }[] }) {
  const data = monthly.map(row => ({ month: row.month, earnings: Number(row.earnings) }));
  return <ResponsiveContainer width="100%" height="100%">
    <LineChart accessibilityLayer={false} data={data} margin={{ top: 12, right: 12, bottom: 8, left: 8 }}>
      <CartesianGrid strokeDasharray="3 3" />
      <XAxis dataKey="month" tick={{ fontSize: 10 }} minTickGap={24} />
      <YAxis tick={{ fontSize: 11 }} tickFormatter={value => `R${value}`} />
      <Tooltip />
      <Line type="monotone" dataKey="earnings" name="Earnings (ZAR)" stroke="#1f5bbd" strokeWidth={2} isAnimationActive={false} />
    </LineChart>
  </ResponsiveContainer>;
}
