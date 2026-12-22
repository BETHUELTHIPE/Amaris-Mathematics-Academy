import type { ReactNode } from "react";

/** A rounded axis top at or above the largest value, chosen so that quarter steps stay readable. */
export function axisTop(values: number[]) {
  const largest = Math.max(0, ...values.filter(Number.isFinite));
  if (!largest) return 1;
  const power = 10 ** Math.floor(Math.log10(largest));
  return ([1, 2, 3, 4, 6, 8, 10].find(step => step * power >= largest) ?? 10) * power;
}

/** Axes for the small tutor charts. Callers provide the same figures as an accessible table. */
export function ChartFrame({ labels, top, format = value => value.toLocaleString("en-ZA"), className, children }: {
  labels: string[]; top: number; format?: (value: number) => string; className: string; children: ReactNode;
}) {
  // Up to six labels are all shown; longer axes name the first of each group so phones can fit them.
  const every = labels.length <= 6 ? 1 : Math.ceil(labels.length / 4);
  const groups = labels.filter((_, index) => index % every === 0);
  return <div className={`mt-4 flex w-full min-w-0 gap-2 text-[11px] text-[#60708a] ${className}`} aria-hidden="true">
    <div className="flex flex-col justify-between pb-6 text-right tabular-nums">
      {[1, .75, .5, .25, 0].map(part => <span key={part} className="h-0 leading-[0]">{format(top * part)}</span>)}
    </div>
    <div className="flex min-w-0 flex-1 flex-col">
      <div className="relative min-h-0 flex-1">
        <div className="absolute inset-0 flex flex-col justify-between">
          {[0, 1, 2, 3, 4].map(line => <span key={line} className="h-0 border-t border-dashed border-[#dce4ef]" />)}
        </div>
        {children}
      </div>
      <div className="flex h-6 items-end">
        {groups.map((label, index) => <span key={index} title={label} className={`min-w-0 truncate ${every === 1 ? "text-center" : ""}`}
          style={{ width: `${Math.min(every, labels.length - index * every) / labels.length * 100}%` }}>{label}</span>)}
      </div>
    </div>
  </div>;
}
