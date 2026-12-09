import { ChartOnView } from "@/components/tutor/chart-on-view";

type Row = { label: string; value: number };

export function TeachingChart({ rows, target }: { rows: Row[]; target?: number }) {
  return <>
    <ChartOnView kind="teaching" rows={rows} target={target} />
    <details className="mt-3 text-sm">
      <summary className="cursor-pointer font-medium text-[#1f5bbd]">View data</summary>
      <table className="mt-2 w-full text-left"><thead><tr><th scope="col">Period or topic</th><th scope="col">Total</th></tr></thead>
        <tbody>{rows.map((row, index) => <tr key={index}><th scope="row" className="break-words py-1 font-normal">{row.label}</th><td>{row.value}</td></tr>)}</tbody>
      </table>
    </details>
  </>;
}
