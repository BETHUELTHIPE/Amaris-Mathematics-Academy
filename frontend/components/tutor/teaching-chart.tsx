"use client";

import { Bar, BarChart, CartesianGrid, ResponsiveContainer, Tooltip, XAxis, YAxis, ReferenceLine } from "recharts";

type Row = { label: string; value: number };

export function TeachingChart({ rows, target }: { rows: Row[]; target?: number }) {
  return <>
    <div className="mt-4 h-60 w-full min-w-0" aria-hidden="true">
      <ResponsiveContainer width="100%" height="100%">
        <BarChart data={rows} margin={{ top: 8, right: 12, bottom: 12, left: 0 }}>
          <CartesianGrid vertical={false} strokeDasharray="3 3" />
          <XAxis dataKey="label" tick={{ fontSize: 10 }} minTickGap={20} />
          <YAxis tick={{ fontSize: 11 }} domain={[0, target ? Math.max(target, ...rows.map(row => row.value)) : "auto"]} />
          <Tooltip />
          {target !== undefined && <ReferenceLine y={target} stroke="#a16207" strokeDasharray="5 4" />}
          <Bar dataKey="value" name="Total" fill="#1f5bbd" radius={[5, 5, 0, 0]} isAnimationActive={false} />
        </BarChart>
      </ResponsiveContainer>
    </div>
    <details className="mt-3 text-sm">
      <summary className="cursor-pointer font-medium text-[#1f5bbd]">View data</summary>
      <table className="mt-2 w-full text-left"><thead><tr><th scope="col">Period or topic</th><th scope="col">Total</th></tr></thead>
        <tbody>{rows.map((row, index) => <tr key={index}><th scope="row" className="break-words py-1 font-normal">{row.label}</th><td>{row.value}</td></tr>)}</tbody>
      </table>
    </details>
  </>;
}
