import { axisTop, ChartFrame } from "@/components/tutor/chart-frame";

type Row = { label: string; value: number };

export function TeachingChart({ rows, target }: { rows: Row[]; target?: number }) {
  const top = axisTop([...rows.map(row => row.value), target ?? 0]);
  return <>
    <ChartFrame className="h-60" top={top} labels={rows.map(row => row.label)}>
      <div className="absolute inset-0 flex items-end">
        {rows.map((row, index) => <div key={index} title={`${row.label}: ${row.value}`} className="flex h-full min-w-0 flex-1 items-end justify-center">
          <div className="w-4/5 rounded-t-[5px] bg-[#1f5bbd]" style={{ height: `${Math.max(0, row.value) / top * 100}%` }} />
        </div>)}
      </div>
      {target !== undefined && <div className="absolute inset-x-0 border-t border-dashed border-[#a16207]" style={{ bottom: `${target / top * 100}%` }} />}
    </ChartFrame>
    <details className="mt-3 text-sm">
      <summary className="cursor-pointer font-medium text-[#1f5bbd]">View data</summary>
      <table className="mt-2 w-full text-left"><thead><tr><th scope="col">Period or topic</th><th scope="col">Total</th></tr></thead>
        <tbody>{rows.map((row, index) => <tr key={index}><th scope="row" className="break-words py-1 font-normal">{row.label}</th><td>{row.value}</td></tr>)}</tbody>
      </table>
    </details>
  </>;
}
